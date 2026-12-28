from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from typing import Any

import httpx2
import pytest
from asgiref.sync import sync_to_async
from django.core.handlers.asgi import ASGIHandler
from pydantic_ai import DeferredToolRequests, DeferredToolResults
from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart, ToolReturnPart
from pydantic_ai.models.function import AgentInfo, FunctionModel

from django_spec_agents import AgentConfig, AgentDeps, build_agent
from django_spec_agents.connectors import CredentialHolder, connector_toolsets
from django_spec_agents.connectors.connector_http_client import connector_http_client
from django_spec_agents.registry.tool_registry import ToolRegistry
from tests.connectors.conftest import request_as
from tests.connectors.test_connector_toolset import (
    CALLS,
    _approved,
    server_module,
    wire,
)
from tests.connectors.test_credential_holder import BOT, _acting
from tests.connectors.testapp.models import PersonalAndTeamPolicy, TenantConnector
from tests.policy.audit.capturing_audit_logger import CapturingAuditLogger

__all__ = ["wire"]

Change = Callable[[], Awaitable[None]]


class _Store:
    """One credential for everyone, until it is signed out of or cannot be read."""

    def __init__(self, credential: str | None = "s3cret-token") -> None:
        self.credential = credential
        self.broken = False
        self.asked: list[Any] = []

    async def get(self, connector: Any, user: Any) -> str | None:
        self.asked.append(user)
        if self.broken:
            raise RuntimeError(f"cannot decrypt {self.credential}")
        return self.credential


class _Rows(PersonalAndTeamPolicy):
    """Permits everything, over rows a test can hide; written with the four methods alone."""

    def __init__(self) -> None:
        self.hidden = False
        self.writes = True
        self.always = True

    def visible(self, request: Any) -> list[TenantConnector]:
        return [] if self.hidden else list(TenantConnector.objects.order_by("pk"))

    def can_write(self, request: Any, connector: TenantConnector) -> bool:
        return self.writes

    def can_always_allow(self, request: Any, connector: TenantConnector, tool_name: str) -> bool:
        return self.always


class _ReadOnce(_Rows):
    """Answers `visible` from rows read once, as a transport that lists them itself does."""

    def __init__(self) -> None:
        super().__init__()
        self.rows: list[TenantConnector] | None = None

    def visible(self, request: Any) -> list[TenantConnector]:
        if self.rows is None:
            self.rows = super().visible(request)
        return self.rows


@pytest.fixture
def sent(wire: None, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The body of every request that reaches the server."""
    bodies: list[str] = []

    class Recording(httpx2.ASGITransport):
        async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
            bodies.append((await request.aread()).decode())
            return await super().handle_async_request(request)

    monkeypatch.setattr(
        server_module,
        "connector_http_client",
        lambda url_policy: connector_http_client(url_policy, lambda: Recording(app=ASGIHandler())),
    )
    return bodies


def _update(**fields: Any) -> Change:
    async def change() -> None:
        await TenantConnector.objects.aupdate(**fields)

    return change


def _sets(target: Any, **attributes: Any) -> Change:
    async def change() -> None:
        for name, value in attributes.items():
            setattr(target, name, value)

    return change


async def _delete() -> None:
    await sync_to_async(TenantConnector.objects.all().delete)()


async def _run(
    member: Any,
    policy: Any,
    store: _Store,
    between: Change | None,
    *,
    audit: CapturingAuditLogger | None = None,
    built: Change | None = None,
    deps: AgentDeps | None = None,
    second: str = "remote__echo",
    **run: Any,
) -> Any:
    """Calls "first", awaits `between`, calls "second"; `built` is awaited before the run starts."""
    words = ["first", "second"] if between else []

    async def model(messages: Any, info: AgentInfo) -> ModelResponse:
        if not words:
            return ModelResponse(parts=[TextPart("done")])
        word = words.pop(0)
        if word == "first" or not between:
            return ModelResponse(parts=[ToolCallPart("remote__echo", {"word": word})])
        await between()
        args = {"word": word} if second == "remote__echo" else {}
        return ModelResponse(parts=[ToolCallPart(second, args)])

    build = lambda: connector_toolsets(policy, request_as(member), store, claimed=())  # noqa: E731
    config = AgentConfig(
        model=FunctionModel(model), toolsets=await sync_to_async(build)(), audit_logger=audit
    )
    if built:
        await built()
    agent = build_agent(ToolRegistry(), config)
    return await agent.run("go", deps=deps or AgentDeps(user=member), **run)


def _last_return(result: Any) -> ToolReturnPart:
    parts = [part for message in result.all_messages() for part in message.parts]
    return [part for part in parts if isinstance(part, ToolReturnPart)][-1]


@pytest.mark.parametrize("policy_type", [_Rows, _ReadOnce])
@pytest.mark.django_db(transaction=True)
async def test_an_always_allow_taken_back_between_two_calls_makes_the_second_ask(
    member: Any, policy_type: type[_Rows]
) -> None:
    await _approved(["echo"], always_allowed_tools=["echo"])

    result = await _run(member, policy_type(), _Store(), _update(always_allowed_tools=[]))

    assert CALLS == ["first"]
    assert isinstance(result.output, DeferredToolRequests)
    assert [call.args for call in result.output.approvals] == [{"word": "second"}]


@pytest.mark.parametrize("lost", ["writes", "always"])
@pytest.mark.django_db(transaction=True)
async def test_an_always_allow_the_policy_stops_admitting_makes_the_second_call_ask(
    member: Any, lost: str
) -> None:
    await _approved(["echo"], always_allowed_tools=["echo"])
    policy = _Rows()

    result = await _run(member, policy, _Store(), _sets(policy, **{lost: False}))

    assert CALLS == ["first"]
    assert isinstance(result.output, DeferredToolRequests)


def _turned_off(policy: _Rows, store: _Store) -> Change:
    return _update(enabled=False)


def _hidden(policy: _Rows, store: _Store) -> Change:
    return _sets(policy, hidden=True)


def _deleted(policy: _Rows, store: _Store) -> Change:
    return _delete


def _signed_out(policy: _Rows, store: _Store) -> Change:
    return _sets(store, credential=None)


@pytest.mark.parametrize(
    ("policy_type", "change", "reason"),
    [
        (_Rows, _turned_off, "it was turned off"),
        (_ReadOnce, _turned_off, "it was turned off"),
        (_Rows, _hidden, "the user can no longer see it"),
        (_ReadOnce, _deleted, "it was removed"),
        (_Rows, _signed_out, "it is no longer connected"),
    ],
    ids=["off", "off-read-once", "hidden", "deleted", "signed-out"],
)
@pytest.mark.django_db(transaction=True)
async def test_a_connector_lost_between_two_calls_refuses_the_second_and_sends_nothing(
    member: Any, sent: list[str], policy_type: type[_Rows], change: Any, reason: str
) -> None:
    await _approved(["echo"], always_allowed_tools=["echo"])
    policy, store, audit = policy_type(), _Store(), CapturingAuditLogger()

    result = await _run(member, policy, store, change(policy, store), audit=audit)

    assert CALLS == ["first"]
    assert len([body for body in sent if "tools/call" in body]) == 1
    refusal = _last_return(result)
    assert refusal.outcome == "failed"
    assert reason in str(refusal.content)
    assert result.output == "done"
    assert [event.success for event in audit.events] == [True, False]


@pytest.mark.django_db(transaction=True)
async def test_a_refused_call_does_not_ask_the_store(member: Any) -> None:
    await _approved(["echo"], always_allowed_tools=["echo"])
    store = _Store()

    await _run(member, _Rows(), store, _update(enabled=False))

    assert len(store.asked) == 2, "once to connect, once before the first call"


@pytest.mark.django_db(transaction=True)
async def test_a_connector_the_agent_holds_is_checked_under_the_agents_credential(
    member: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(TenantConnector, "credential_holder", lambda self: CredentialHolder.AGENT)
    await _approved(["echo"], always_allowed_tools=["echo"])
    store = _Store()

    await _run(member, _Rows(), store, _sets(store), deps=_acting(member))

    assert CALLS == ["first", "second"]
    assert store.asked == [BOT, BOT, BOT]


@pytest.mark.parametrize("read_once", ["allowed_tools", "approved_tools", "credential"])
@pytest.mark.django_db(transaction=True)
async def test_what_a_run_reads_once_holds_until_it_ends(member: Any, read_once: str) -> None:
    await _approved(["echo"], always_allowed_tools=["echo"])
    store = _Store()
    replaced = _sets(store, credential="another-token")

    await _run(
        member,
        _Rows(),
        store,
        replaced if read_once == "credential" else _update(**{read_once: []}),
    )

    assert CALLS == ["first", "second"]


@pytest.mark.django_db(transaction=True)
async def test_an_always_allow_added_during_a_run_waits_for_the_next(member: Any) -> None:
    await _approved(["echo", "big"], always_allowed_tools=["echo"])

    allowed = _update(always_allowed_tools=["echo", "big"])

    result = await _run(member, _Rows(), _Store(), allowed, second="remote__big")

    assert CALLS == ["first"]
    assert isinstance(result.output, DeferredToolRequests)


@pytest.mark.django_db(transaction=True)
async def test_a_shared_connector_signed_out_of_refuses_and_a_public_one_goes_on(
    member: Any,
) -> None:
    await _approved(["echo"], always_allowed_tools=["echo"], shared_credential=True)
    keyed, public = _Store(), _Store(None)

    await _run(member, _Rows(), keyed, _sets(keyed, credential=None))
    assert CALLS == ["first"]
    CALLS.clear()
    await _run(member, _Rows(), public, _sets(public))

    assert CALLS == ["first", "second"]
    assert public.asked == [None]


@pytest.mark.django_db(transaction=True)
async def test_a_check_that_raises_refuses_the_call_and_names_no_credential(
    member: Any, caplog: pytest.LogCaptureFixture
) -> None:
    await _approved(["echo"], always_allowed_tools=["echo"])
    store = _Store()

    result = await _run(member, _Rows(), store, _sets(store, broken=True))

    assert CALLS == ["first"]
    assert "could not be checked" in str(_last_return(result).content)
    assert "s3cret" not in repr(result.all_messages())
    [record] = [r for r in caplog.records if "could not be checked" in r.getMessage()]
    assert record.levelno == logging.WARNING
    assert "s3cret" not in record.getMessage()


async def _approve_and_resume(
    member: Any,
    policy: Any,
    store: _Store,
    asked: Any,
    audit: CapturingAuditLogger,
    built: Change | None = None,
) -> Any:
    [call] = asked.output.approvals
    return await _run(
        member,
        policy,
        store,
        None,
        audit=audit,
        built=built,
        message_history=asked.all_messages(),
        deferred_tool_results=DeferredToolResults(approvals={call.tool_call_id: True}),
    )


@pytest.mark.django_db(transaction=True)
async def test_a_call_the_person_just_approved_is_not_asked_again(member: Any) -> None:
    await _approved(["echo"], always_allowed_tools=["echo"])
    audit = CapturingAuditLogger()
    asked = await _run(member, _Rows(), _Store(), _update(always_allowed_tools=[]))

    done = await _approve_and_resume(member, _Rows(), _Store(), asked, audit)

    assert CALLS == ["first", "second"]
    assert done.output == "done"
    assert [event.clearance for event in audit.events] == ["approved"]


@pytest.mark.django_db(transaction=True)
async def test_an_approved_call_is_refused_once_the_connector_is_turned_off(member: Any) -> None:
    await _approved(["echo"])
    store, audit = _Store(), CapturingAuditLogger()
    asked = await _run(member, _Rows(), store, _sets(store))

    done = await _approve_and_resume(
        member, _Rows(), store, asked, audit, built=_update(enabled=False)
    )

    assert CALLS == []
    assert "it was turned off" in str(_last_return(done).content)
