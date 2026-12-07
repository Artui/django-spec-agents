from __future__ import annotations

import asyncio
import threading
import time
from dataclasses import replace
from typing import Any

import anyio
import httpx2
import pytest
from asgiref.sync import sync_to_async
from django.core.handlers.asgi import ASGIHandler
from django_service_specs import Parameters
from pydantic_ai.models.function import FunctionModel
from pydantic_ai.toolsets import FunctionToolset

from django_spec_agents import AgentConfig, AgentDeps, build_agent
from django_spec_agents.connectors import connector_toolsets
from django_spec_agents.connectors.connector_http_client import connector_http_client
from django_spec_agents.registry.tool_registry import ToolRegistry
from tests.connectors.conftest import request_as
from tests.connectors.test_connector_toolset import (
    _ECHO,
    CALLS,
    _approved,
    _Gate,
    _Script,
    _serve,
    _Store,
    server_module,
)

HELD = threading.Event()


def _hold() -> dict[str, Any]:
    HELD.set()
    time.sleep(0.3)
    return {}


class _Hanging(httpx2.AsyncBaseTransport):
    def __init__(self, reached: asyncio.Event) -> None:
        self.reached = reached

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        self.reached.set()
        await asyncio.Event().wait()
        raise AssertionError


class _CancelledOnEntry(FunctionToolset[Any]):
    async def __aenter__(self) -> Any:
        raise asyncio.CancelledError


class _SlowClose(httpx2.AsyncBaseTransport):
    def __init__(self) -> None:
        self.closed = False

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        raise AssertionError

    async def aclose(self) -> None:
        await anyio.lowlevel.checkpoint()
        self.closed = True


class _CancelsOnEntry(FunctionToolset[Any]):
    def __init__(self, scope: anyio.CancelScope) -> None:
        super().__init__()
        self.scope = scope

    async def __aenter__(self) -> Any:
        self.scope.cancel()
        await anyio.lowlevel.checkpoint()
        raise AssertionError


class _GroupOnEntry(FunctionToolset[Any]):
    async def __aenter__(self) -> Any:
        raise BaseExceptionGroup("connect", [asyncio.CancelledError()])


class _Recorded:
    def __init__(self) -> None:
        self.clients: list[httpx2.AsyncClient] = []
        self.used: set[int] = set()
        self.hang: asyncio.Event | None = None

    def client(self, url_policy: Any) -> httpx2.AsyncClient:
        index = len(self.clients)

        def factory() -> httpx2.AsyncBaseTransport:
            self.used.add(index)
            if self.hang is not None:
                return _Hanging(self.hang)
            return httpx2.ASGITransport(app=ASGIHandler())

        self.clients.append(connector_http_client(url_policy, factory))
        return self.clients[-1]

    def open_after(self, built: int) -> list[bool]:
        """Whether each client a run built is still open; the templates' never connect."""
        assert not self.used & set(range(built))
        return [not client.is_closed for client in self.clients[built:]]


@pytest.fixture(autouse=True)
def recorded(settings: Any, monkeypatch: pytest.MonkeyPatch) -> _Recorded:
    settings.ROOT_URLCONF = "tests.connectors.test_connector_toolset"
    CALLS.clear()
    HELD.clear()
    _serve(_ECHO, ("hold", _hold, Parameters.of(), "Hold."))
    wire = _Recorded()
    monkeypatch.setattr(server_module, "connector_http_client", wire.client)
    return wire


class _BrokenStore(_Store):
    async def get(self, connector: Any, user: Any) -> str:
        raise RuntimeError("store down")


class _StuckStore(_Store):
    def __init__(self) -> None:
        self.asked = asyncio.Event()

    async def get(self, connector: Any, user: Any) -> str:
        self.asked.set()
        await asyncio.Event().wait()
        raise AssertionError


async def _templates(user: Any, store: Any = None) -> list[Any]:
    policy = _Gate(writes=True, always=True)
    build = lambda: connector_toolsets(  # noqa: E731
        policy, request_as(user), store or _Store(), claimed=()
    )
    return await sync_to_async(build)()


async def _run(script: _Script, user: Any, templates: list[Any]) -> Any:
    config = AgentConfig(model=FunctionModel(script), toolsets=templates)
    return await build_agent(ToolRegistry(), config).run("go", deps=AgentDeps(user=user))


async def _connector() -> None:
    await _approved(["echo", "hold"], always_allowed_tools=["echo", "hold"])


@pytest.mark.django_db(transaction=True)
async def test_a_run_closes_the_client_it_connected_with_after_its_last_step(
    member: Any, recorded: _Recorded
) -> None:
    await _connector()
    templates = await _templates(member)
    built = len(recorded.clients)
    script = _Script([("remote__echo", {"word": "a"})], [("remote__echo", {"word": "b"})])

    await _run(script, member, templates)

    assert CALLS == ["a", "b"]
    assert recorded.used
    assert recorded.open_after(built) == [False]


@pytest.mark.django_db(transaction=True)
async def test_two_runs_on_one_template_each_connect_and_close_their_own_client(
    member: Any, recorded: _Recorded
) -> None:
    await _connector()
    templates = await _templates(member)
    built = len(recorded.clients)

    await _run(_Script([("remote__echo", {"word": "a"})]), member, templates)
    await _run(_Script([("remote__echo", {"word": "b"})]), member, templates)

    assert CALLS == ["a", "b"]
    assert recorded.open_after(built) == [False, False]


@pytest.mark.django_db(transaction=True)
async def test_a_run_whose_connect_is_refused_still_closes_its_client(
    member: Any, recorded: _Recorded, dns: dict[str, list[str]]
) -> None:
    await _connector()
    templates = await _templates(member)
    built = len(recorded.clients)
    dns["mcp.example.com"] = ["127.0.0.1"]

    await _run(_Script("done"), member, templates)

    assert recorded.open_after(built) == [False]


@pytest.mark.django_db(transaction=True)
async def test_a_run_whose_credential_fails_leaves_the_connector_out_and_closes_its_client(
    member: Any, recorded: _Recorded, caplog: pytest.LogCaptureFixture
) -> None:
    await _connector()
    templates = await _templates(member, _BrokenStore())
    built = len(recorded.clients)

    await _run(_Script("done"), member, templates)

    assert "resolving its credential failed" in caplog.text
    assert recorded.open_after(built) == [False]


@pytest.mark.django_db(transaction=True)
async def test_a_run_cancelled_while_resolving_its_credential_closes_its_client(
    member: Any, recorded: _Recorded, caplog: pytest.LogCaptureFixture
) -> None:
    await _connector()
    store = _StuckStore()
    templates = await _templates(member, store)
    built = len(recorded.clients)
    run = asyncio.ensure_future(_run(_Script("done"), member, templates))
    await asyncio.wait_for(store.asked.wait(), 5)

    run.cancel()
    with pytest.raises(asyncio.CancelledError):
        await run

    assert recorded.open_after(built) == [False]
    assert "left the run" not in caplog.text


@pytest.mark.django_db(transaction=True)
async def test_a_run_cancelled_during_a_tool_call_closes_its_client_and_stays_cancelled(
    member: Any, recorded: _Recorded
) -> None:
    await _connector()
    templates = await _templates(member)
    built = len(recorded.clients)
    run = asyncio.ensure_future(_run(_Script([("remote__hold", {})]), member, templates))
    await asyncio.to_thread(HELD.wait, 5)

    run.cancel()
    with pytest.raises(asyncio.CancelledError):
        await run

    assert recorded.open_after(built) == [False]


@pytest.mark.django_db(transaction=True)
async def test_entering_a_template_that_has_not_connected_holds_and_closes_nothing(
    member: Any, recorded: _Recorded
) -> None:
    await _connector()
    [template] = await _templates(member)

    async with template:
        pass

    assert template.client is None
    assert recorded.used == set()


@pytest.mark.django_db(transaction=True)
async def test_a_run_cancelled_while_connecting_closes_its_client_and_stays_cancelled(
    member: Any, recorded: _Recorded
) -> None:
    await _connector()
    templates = await _templates(member)
    built = len(recorded.clients)
    recorded.hang = asyncio.Event()
    run = asyncio.ensure_future(_run(_Script("done"), member, templates))
    await asyncio.wait_for(recorded.hang.wait(), 5)

    run.cancel()
    with pytest.raises(asyncio.CancelledError):
        await run

    assert recorded.open_after(built) == [False]


@pytest.mark.django_db(transaction=True)
async def test_a_template_cancelled_on_entry_stays_cancelled_with_no_client_to_close(
    member: Any, recorded: _Recorded
) -> None:
    await _connector()
    [template] = await _templates(member)
    cancelled = replace(template, wrapped=_CancelledOnEntry())

    with pytest.raises(asyncio.CancelledError):
        await cancelled.__aenter__()

    assert cancelled.client is None


@pytest.mark.django_db(transaction=True)
async def test_a_scope_cancelled_while_connecting_lets_the_transport_finish_closing(
    member: Any, recorded: _Recorded
) -> None:
    await _connector()
    [template] = await _templates(member)
    transport = _SlowClose()
    reached = False

    with anyio.CancelScope() as scope:
        toolset = replace(
            template, wrapped=_CancelsOnEntry(scope), client=httpx2.AsyncClient(transport=transport)
        )
        await toolset.__aenter__()
        reached = True

    assert scope.cancelled_caught
    assert not reached
    assert transport.closed


@pytest.mark.django_db(transaction=True)
async def test_a_scope_cancelled_before_exit_lets_the_transport_finish_closing(
    member: Any, recorded: _Recorded
) -> None:
    await _connector()
    [template] = await _templates(member)
    transport = _SlowClose()
    toolset = replace(
        template, wrapped=FunctionToolset(), client=httpx2.AsyncClient(transport=transport)
    )
    reached = False

    with anyio.CancelScope() as scope:
        await toolset.__aenter__()
        scope.cancel()
        await toolset.__aexit__(None, None, None)
        await anyio.lowlevel.checkpoint()
        reached = True

    assert scope.cancelled_caught
    assert not reached
    assert transport.closed


@pytest.mark.django_db(transaction=True)
async def test_a_cancellation_group_raised_while_connecting_propagates_and_closes_the_client(
    member: Any, recorded: _Recorded
) -> None:
    await _connector()
    [template] = await _templates(member)
    client = httpx2.AsyncClient(transport=_SlowClose())
    toolset = replace(template, wrapped=_GroupOnEntry(), client=client)

    with pytest.raises(BaseExceptionGroup):
        await toolset.__aenter__()

    assert client.is_closed
