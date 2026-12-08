from __future__ import annotations

import asyncio
import importlib
import logging
from typing import Any

import httpx2
import pytest
from asgiref.sync import sync_to_async
from pydantic_ai import Agent, FunctionToolset
from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.models.test import TestModel
from pydantic_ai.tools import RunContext
from pydantic_ai.usage import RunUsage

from django_spec_agents import AgentDeps
from django_spec_agents.connectors import (
    ApprovedTool,
    ConnectorLimits,
    ConnectorToolset,
    connector_toolsets,
)
from django_spec_agents.connectors.connector_http_client import connector_http_client
from django_spec_agents.types.unavailable_instruction import UNAVAILABLE_INSTRUCTION
from tests.connectors.conftest import request_as
from tests.connectors.testapp.models import PersonalAndTeamPolicy, TenantConnector

URL = "https://mcp.example.com/mcp/"
server_module = importlib.import_module("django_spec_agents.connectors.utils")


_REASON = (
    "`remote__echo`: its server could not be reached, or it is not signed in; the user, or an "
    "editor of a shared connector, connects it"
)
_NOT_CONNECTED = "`remote__echo`: the user has not connected it; they connect it with Connect"
_NO_ONE = "`remote__echo`: no one has connected this shared connector; an editor connects it"


class _Refusing:
    def __init__(self) -> None:
        self.requests = 0

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        self.requests += 1
        await send({"type": "http.response.start", "status": 401, "headers": []})
        await send({"type": "http.response.body", "body": b"upstream-detail"})


class _Hanging:
    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        await asyncio.Event().wait()


class _Store:
    def __init__(self, credential: str | None = "token") -> None:
        self.credential = credential
        self.gets = 0

    async def get(self, connector: Any, user: Any) -> str | None:
        self.gets += 1
        return self.credential

    async def save(self, connector: Any, user: Any, credential: Any) -> None: ...

    async def revoke(self, connector: Any, user: Any) -> None: ...

    async def revoke_all(self, connector: Any) -> None: ...


class _Seen:
    def __init__(self, server: _Refusing | None = None) -> None:
        self.server = server
        self.tools: list[set[str]] = []
        self.instructions: list[str] = []
        self.requests: list[int] = []

    def __call__(self, messages: Any, info: AgentInfo) -> ModelResponse:
        self.tools.append({tool.name for tool in info.function_tools})
        self.instructions.append(info.instructions or "")
        self.requests.append(self.server.requests if self.server else 0)
        if len(self.tools) == 1:
            return ModelResponse(parts=[ToolCallPart("_local", {})])
        return ModelResponse(parts=[TextPart("done")])


def _local() -> str:
    """A tool of the host's own."""
    return "local"


def _serve(monkeypatch: pytest.MonkeyPatch, app: Any) -> None:
    transport = httpx2.ASGITransport(app=app)
    monkeypatch.setattr(
        server_module,
        "connector_http_client",
        lambda url_policy: connector_http_client(url_policy, lambda: transport),
    )


async def _connector_toolsets(
    member: Any, store: _Store | None = None, *, shared: bool = False
) -> list[Any]:
    connector = TenantConnector(
        name="remote", url=URL, allowed_tools=["echo"], owner=member, shared_credential=shared
    )
    connector.set_approved_tools([ApprovedTool(name="echo", schema_hash="approved")])
    await sync_to_async(connector.save)()
    build = lambda: connector_toolsets(  # noqa: E731
        PersonalAndTeamPolicy(), request_as(member), store or _Store(), claimed=()
    )
    return await sync_to_async(build)()


async def _run_copy(template: Any, user: Any) -> ConnectorToolset:
    ctx = RunContext(deps=AgentDeps(user=user), model=TestModel(), usage=RunUsage())
    run = await template.for_run(ctx)
    async with run:
        await run.get_tools(ctx)
    return run


def _agent(seen: _Seen, toolsets: list[Any]) -> Agent[AgentDeps, str]:
    local = FunctionToolset([_local])
    return Agent(FunctionModel(seen), toolsets=[local, *toolsets], deps_type=AgentDeps)


@pytest.mark.django_db(transaction=True)
async def test_a_connector_its_server_refuses_leaves_the_run_and_is_named(
    monkeypatch: pytest.MonkeyPatch, member: Any
) -> None:
    server = _Refusing()
    _serve(monkeypatch, server)
    seen = _Seen(server)

    result = await _agent(seen, await _connector_toolsets(member)).run(
        "go", deps=AgentDeps(user=member)
    )

    assert result.output == "done"
    assert seen.tools == [{"_local"}, {"_local"}]
    assert UNAVAILABLE_INSTRUCTION in seen.instructions[1]
    assert _REASON in seen.instructions[1]
    assert "upstream-detail" not in seen.instructions[1]
    assert seen.requests[0] > 0
    assert seen.requests[0] == seen.requests[1] == server.requests


@pytest.mark.django_db(transaction=True)
async def test_a_server_that_refuses_a_held_credential_leaves_the_run_unreachable(
    monkeypatch: pytest.MonkeyPatch, member: Any
) -> None:
    _serve(monkeypatch, _Refusing())
    [template] = await _connector_toolsets(member)

    assert (await _run_copy(template, member)).left == "unreachable"


@pytest.mark.django_db(transaction=True)
async def test_a_member_who_has_not_connected_sends_the_server_nothing_and_is_told_so(
    monkeypatch: pytest.MonkeyPatch, member: Any
) -> None:
    server = _Refusing()
    _serve(monkeypatch, server)
    toolsets = await _connector_toolsets(member, _Store(None))
    seen = _Seen(server)

    result = await _agent(seen, toolsets).run("go", deps=AgentDeps(user=member))

    assert server.requests == 0
    assert result.output == "done"
    assert seen.tools == [{"_local"}, {"_local"}]
    assert UNAVAILABLE_INSTRUCTION in seen.instructions[1]
    assert _NOT_CONNECTED in seen.instructions[1]
    assert "could not be reached" not in seen.instructions[1]
    assert (await _run_copy(toolsets[0], member)).left == "not_connected"
    assert server.requests == 0


@pytest.mark.django_db(transaction=True)
async def test_a_shared_connector_with_no_key_that_its_server_refuses_is_not_connected(
    monkeypatch: pytest.MonkeyPatch, member: Any
) -> None:
    server = _Refusing()
    _serve(monkeypatch, server)
    toolsets = await _connector_toolsets(member, _Store(None), shared=True)
    seen = _Seen(server)

    await _agent(seen, toolsets).run("go", deps=AgentDeps(user=member))

    assert server.requests > 0
    assert _NO_ONE in seen.instructions[1]
    assert "could not be reached" not in seen.instructions[1]
    assert (await _run_copy(toolsets[0], member)).left == "not_connected"


class _Raising(_Store):
    async def get(self, connector: Any, user: Any) -> str | None:
        raise RuntimeError("refresh token revoked upstream")


@pytest.mark.parametrize("shared", [False, True], ids=["per-member", "shared"])
@pytest.mark.django_db(transaction=True)
async def test_a_credential_that_fails_to_resolve_leaves_the_run_unreachable(
    monkeypatch: pytest.MonkeyPatch, member: Any, shared: bool
) -> None:
    server = _Refusing()
    _serve(monkeypatch, server)
    toolsets = await _connector_toolsets(member, _Raising(), shared=shared)
    seen = _Seen(server)

    await _agent(seen, toolsets).run("go", deps=AgentDeps(user=member))

    assert server.requests == 0
    assert _REASON in seen.instructions[1]
    assert (await _run_copy(toolsets[0], member)).left == "unreachable"


@pytest.mark.django_db(transaction=True)
async def test_a_member_who_has_not_connected_is_logged_at_info(
    monkeypatch: pytest.MonkeyPatch, member: Any, caplog: pytest.LogCaptureFixture
) -> None:
    _serve(monkeypatch, _Refusing())
    [template] = await _connector_toolsets(member, _Store(None))
    caplog.set_level(logging.INFO)

    await _run_copy(template, member)

    [record] = [r for r in caplog.records if "left the run" in r.getMessage()]
    assert (record.levelno, record.exc_info) == (logging.INFO, None)


@pytest.mark.parametrize("credential", [None, "token"], ids=["not-connected", "connected"])
@pytest.mark.django_db(transaction=True)
async def test_a_run_reads_the_store_once_per_connector(
    monkeypatch: pytest.MonkeyPatch, member: Any, credential: str | None
) -> None:
    _serve(monkeypatch, _Refusing())
    store = _Store(credential)
    agent = _agent(_Seen(), await _connector_toolsets(member, store))

    await agent.run("go", deps=AgentDeps(user=member))
    assert store.gets == 1
    await agent.run("again", deps=AgentDeps(user=member))
    assert store.gets == 2


@pytest.mark.django_db(transaction=True)
async def test_a_cancelled_run_stays_cancelled(
    monkeypatch: pytest.MonkeyPatch, member: Any
) -> None:
    _serve(monkeypatch, _Hanging())
    agent = _agent(_Seen(), await _connector_toolsets(member))
    run = asyncio.create_task(agent.run("go", deps=AgentDeps(user=member)))
    await asyncio.sleep(0.2)

    run.cancel()

    with pytest.raises(asyncio.CancelledError):
        await run


class _Counting(FunctionToolset[Any]):
    def __init__(self, *, fail_on: str = "", cancel_on: str = "") -> None:
        super().__init__([_echo])
        self.fail_on = fail_on
        self.cancel_on = cancel_on
        self.listings = 0
        self.open = 0
        self.entered = 0

    async def for_run(self, ctx: Any) -> Any:
        if self.fail_on == "resolve":
            raise RuntimeError("refresh token revoked upstream")
        return await super().for_run(ctx)

    async def __aenter__(self) -> _Counting:
        if self.cancel_on == "enter":
            raise asyncio.CancelledError
        self.open += 1
        self.entered += 1
        return await super().__aenter__()

    async def __aexit__(self, *args: Any) -> bool | None:
        self.open -= 1
        return await super().__aexit__(*args)

    async def get_tools(self, ctx: Any) -> Any:
        self.listings += 1
        if self.cancel_on == "list":
            await asyncio.Event().wait()
        if self.fail_on == "list":
            raise ConnectionError("refused")
        return await super().get_tools(ctx)


def _echo(word: str) -> str:
    """Echo a word."""
    return word


def _wrapping(wrapped: _Counting) -> ConnectorToolset:
    return ConnectorToolset(
        wrapped,
        connector_id="1",
        prefix="remote",
        host="mcp.example.com",
        allowed=frozenset({"echo"}),
        approved=frozenset({ApprovedTool(name="echo", schema_hash="stale")}),
        always_allowed=frozenset(),
        claimed=frozenset(),
        limits=ConnectorLimits(),
    )


async def test_a_reachable_server_is_listed_once_per_run() -> None:
    wrapped = _Counting()
    seen = _Seen()
    agent = Agent(FunctionModel(seen), toolsets=[FunctionToolset([_local]), _wrapping(wrapped)])

    await agent.run("go")
    await agent.run("again")

    assert wrapped.listings == 2
    assert "`remote__echo`: its server no longer offers it" in seen.instructions[0]


@pytest.mark.parametrize(("fail_on", "entered"), [("list", 1), ("resolve", 0)])
async def test_a_failure_after_the_run_starts_leaves_the_connector_out(
    fail_on: str, entered: int
) -> None:
    wrapped = _Counting(fail_on=fail_on)
    seen = _Seen()
    agent = Agent(FunctionModel(seen), toolsets=[_wrapping(wrapped)])

    assert (await agent.run("go")).output == "done"
    assert "`remote__echo`: its server could not be reached" in seen.instructions[0]
    assert (wrapped.open, wrapped.entered) == (0, entered)


@pytest.mark.parametrize("fail_on", ["list", "resolve", ""])
async def test_left_names_why_a_wrapped_toolset_left_the_run(fail_on: str) -> None:
    ctx = RunContext(deps=None, model=TestModel(), usage=RunUsage())
    run = await _wrapping(_Counting(fail_on=fail_on)).for_run(ctx)
    async with run:
        await run.get_tools(ctx)

    assert run.left == ("unreachable" if fail_on else None)


async def test_a_cancellation_while_connecting_is_not_a_connector_failure() -> None:
    agent = Agent(FunctionModel(_Seen()), toolsets=[_wrapping(_Counting(cancel_on="enter"))])

    with pytest.raises(asyncio.CancelledError):
        await agent.run("go")


async def test_a_run_cancelled_while_listing_stays_cancelled(
    caplog: pytest.LogCaptureFixture,
) -> None:
    agent = Agent(FunctionModel(_Seen()), toolsets=[_wrapping(_Counting(cancel_on="list"))])
    run = asyncio.create_task(agent.run("go"))
    await asyncio.sleep(0.05)

    run.cancel()

    with pytest.raises(asyncio.CancelledError):
        await run
    assert [r for r in caplog.records if "left the run" in r.getMessage()] == []


async def test_a_nested_entry_closes_the_server_once_the_last_exits() -> None:
    wrapped = _Counting()
    toolset = _wrapping(wrapped)

    async with toolset:
        async with toolset:
            assert wrapped.open == 2
        assert wrapped.open == 1

    await toolset.__aexit__(None, None, None)
    assert wrapped.open == 0
