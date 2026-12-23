from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from asgiref.sync import sync_to_async
from django.contrib.auth.models import AnonymousUser
from django_service_specs import Impersonating
from pydantic_ai import Agent
from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart
from pydantic_ai.models.function import AgentInfo, FunctionModel

from django_spec_agents import AgentDeps, AuditCapability
from django_spec_agents.connectors import (
    ApprovedTool,
    ConnectorNotConnectedError,
    CredentialHolder,
    connector_auth,
    connector_toolsets,
    connector_view_toolset,
    credential_user,
)
from tests.connectors.conftest import request_as
from tests.connectors.test_connector_toolsets import URL, _PairStore, _Store, _Wire, wire
from tests.connectors.testapp.models import PersonalAndTeamPolicy, TenantConnector
from tests.policy.audit.capturing_audit_logger import CapturingAuditLogger

__all__ = ["wire"]

BOT = SimpleNamespace(username="bot")
ANONYMOUS = AnonymousUser()
REQUESTER, AGENT, SHARED = CredentialHolder
TOKENS = {"member": "member-token", "bot": "bot-token", None: "team-key"}


def _acting(user: Any) -> AgentDeps:
    links = (("agent", "triage"), ("user", "1"))
    return AgentDeps(user=user, principal=SimpleNamespace(chain=(BOT, user)), chain=links)


def _held_by(monkeypatch: pytest.MonkeyPatch, holder: CredentialHolder) -> None:
    monkeypatch.setattr(TenantConnector, "credential_holder", lambda self: holder)


async def _toolset(member: Any, store: _Store) -> Any:
    connector = TenantConnector(name="remote", url=URL, allowed_tools=["echo"], owner=member)
    connector.set_approved_tools([ApprovedTool(name="echo", schema_hash="approved")])
    await sync_to_async(connector.save)()
    build = sync_to_async(connector_toolsets)
    [toolset] = await build(PersonalAndTeamPolicy(), request_as(member), store, claimed=())
    return toolset


async def _told(toolset: Any, deps: AgentDeps) -> str:
    """Run once and return the instructions the model was sent."""
    told: list[str] = []

    def answer(messages: Any, info: AgentInfo) -> ModelResponse:
        told.append(info.instructions or "")
        return ModelResponse(parts=[TextPart("done")])

    agent = Agent(FunctionModel(answer), toolsets=[toolset], deps_type=AgentDeps)
    await agent.run("go", deps=deps)
    return told[0]


@pytest.mark.parametrize(("shared", "holder"), [(True, SHARED), (False, REQUESTER)])
def test_a_connector_that_says_nothing_follows_its_shared_flag(
    shared: bool, holder: CredentialHolder
) -> None:
    assert TenantConnector(shared_credential=shared).credential_holder() is holder


@pytest.mark.parametrize(
    ("holder", "agent", "held"),
    [
        (REQUESTER, None, "member"),
        (REQUESTER, BOT, "member"),
        (AGENT, None, "member"),
        (AGENT, BOT, BOT),
        (SHARED, None, None),
        (SHARED, BOT, None),
    ],
)
def test_the_holder_decides_whose_credential_it_is(
    monkeypatch: pytest.MonkeyPatch, holder: CredentialHolder, agent: Any, held: Any
) -> None:
    _held_by(monkeypatch, holder)

    assert credential_user(TenantConnector(), "member", agent=agent) == held


@pytest.mark.parametrize("user", [None, ANONYMOUS], ids=["none", "anonymous"])
def test_an_agent_with_no_requester_is_refused_the_requesters_credential(user: Any) -> None:
    with pytest.raises(ConnectorNotConnectedError):
        credential_user(TenantConnector(name="mine"), user, agent=BOT)


@pytest.mark.parametrize("user", [None, ANONYMOUS], ids=["none", "anonymous"])
def test_a_run_with_no_named_agent_still_asks_the_store_for_whoever_it_has(user: Any) -> None:
    assert credential_user(TenantConnector(name="mine"), user) is user


@pytest.mark.parametrize(
    ("holder", "asked", "token"),
    [
        (REQUESTER, "member", "member-token"),
        (AGENT, "bot", "bot-token"),
        (SHARED, None, "team-key"),
    ],
)
@pytest.mark.django_db(transaction=True)
async def test_a_named_agents_run_connects_with_the_holders_credential(
    monkeypatch: pytest.MonkeyPatch,
    wire: _Wire,
    member: Any,
    holder: CredentialHolder,
    asked: str | None,
    token: str,
) -> None:
    _held_by(monkeypatch, holder)
    store = _Store(TOKENS)
    toolset = await _toolset(member, store)

    await _told(toolset, _acting(member))

    assert {user for _, user in store.asked} == {asked}
    assert {r.get("authorization") for r in wire.requests} == {f"Bearer {token}"}


@pytest.mark.parametrize(
    ("holder", "reason"),
    [
        (REQUESTER, "`remote__echo`: the user has not connected it"),
        (AGENT, "`remote__echo`: the agent acting here holds no credential for it"),
    ],
)
@pytest.mark.django_db(transaction=True)
async def test_a_holder_with_no_credential_leaves_the_run_and_is_named(
    monkeypatch: pytest.MonkeyPatch,
    wire: _Wire,
    member: Any,
    holder: CredentialHolder,
    reason: str,
) -> None:
    _held_by(monkeypatch, holder)
    toolset = await _toolset(member, _Store(dict.fromkeys(TOKENS)))

    assert reason in await _told(toolset, _acting(member))
    assert wire.requests == []


@pytest.mark.django_db(transaction=True)
async def test_an_agent_held_connector_in_a_persons_run_names_the_person(
    monkeypatch: pytest.MonkeyPatch, wire: _Wire, member: Any
) -> None:
    _held_by(monkeypatch, AGENT)
    toolset = await _toolset(member, _Store(dict.fromkeys(TOKENS)))

    assert "the user has not connected it" in await _told(toolset, AgentDeps(user=member))


@pytest.mark.django_db(transaction=True)
async def test_a_requesters_connector_leaves_a_run_no_one_asked_for(
    wire: _Wire, member: Any
) -> None:
    store = _Store(TOKENS)
    toolset = await _toolset(member, store)

    told = await _told(toolset, _acting(None))

    assert "`remote__echo`: it connects as the person who asks, and no one asked" in told
    assert (store.asked, wire.requests) == ([], [])


@pytest.mark.django_db(transaction=True)
async def test_connector_auth_connects_as_the_agent_that_holds_the_credential(
    monkeypatch: pytest.MonkeyPatch, member: Any
) -> None:
    _held_by(monkeypatch, AGENT)
    auth = connector_auth(TenantConnector(name="mine"), _Store(TOKENS))

    assert await auth(SimpleNamespace(deps=_acting(member))) == "bot-token"
    assert await auth(SimpleNamespace(deps=AgentDeps(user=member))) == "member-token"


@pytest.mark.django_db(transaction=True)
async def test_a_view_of_an_agent_held_connector_needs_the_viewers_own_credential(
    monkeypatch: pytest.MonkeyPatch, member: Any
) -> None:
    _held_by(monkeypatch, AGENT)
    store = _Store({**TOKENS, "member": None})

    with pytest.raises(ConnectorNotConnectedError):
        await connector_view_toolset(TenantConnector(name="mine", url=URL), store, member)

    assert [user for _, user in store.asked] == ["member"]


@pytest.mark.django_db(transaction=True)
async def test_a_holder_of_everyone_connects_with_no_key_though_the_flag_is_off(
    monkeypatch: pytest.MonkeyPatch, wire: _Wire, member: Any
) -> None:
    _held_by(monkeypatch, SHARED)
    toolset = await _toolset(member, _Store(dict.fromkeys(TOKENS)))
    assert toolset.connector.shared_credential is False

    await _told(toolset, _acting(member))

    assert wire.requests
    assert {r.get("authorization") for r in wire.requests} == {None}


@pytest.mark.django_db(transaction=True)
async def test_a_view_of_a_holder_of_everyone_connects_with_no_key_though_the_flag_is_off(
    monkeypatch: pytest.MonkeyPatch, member: Any
) -> None:
    _held_by(monkeypatch, SHARED)
    connector = TenantConnector(name="mine", url=URL)
    assert connector.shared_credential is False

    await connector_view_toolset(connector, _Store(dict.fromkeys(TOKENS)), member)


@pytest.mark.django_db(transaction=True)
async def test_a_pair_refreshed_for_the_agent_is_saved_back_under_the_agent(
    monkeypatch: pytest.MonkeyPatch, wire: _Wire, member: Any
) -> None:
    _held_by(monkeypatch, AGENT)
    store = _PairStore()

    await _told(await _toolset(member, store), _acting(member))

    assert [holder for holder, _ in store.saved] == [BOT]


def _impersonating(member: Any, subject: Any) -> AgentDeps:
    return AgentDeps(user=member, principal=Impersonating(member, subject))


@pytest.mark.parametrize("holder", CredentialHolder)
@pytest.mark.django_db(transaction=True)
async def test_an_impersonated_run_uses_no_connector_and_the_model_is_told(
    monkeypatch: pytest.MonkeyPatch,
    wire: _Wire,
    member: Any,
    other: Any,
    holder: CredentialHolder,
) -> None:
    _held_by(monkeypatch, holder)
    store = _Store({**TOKENS, "other": "other-token"})
    toolset = await _toolset(member, store)

    told = await _told(toolset, _impersonating(member, other))

    assert "`remote__echo`: nobody's connector is used in a run logged in as somebody else" in told
    assert (store.asked, wire.requests) == ([], [])


@pytest.mark.django_db(transaction=True)
async def test_an_impersonated_run_reaches_no_connector_tool_and_so_audits_none(
    wire: _Wire, member: Any, other: Any
) -> None:
    audit, offered = CapturingAuditLogger(), []

    def answer(messages: Any, info: AgentInfo) -> ModelResponse:
        offered.append(info.function_tools)
        called = len(offered) > 1
        return ModelResponse([TextPart("done") if called else ToolCallPart("remote__echo", {})])

    toolset = await _toolset(member, _Store(TOKENS))
    agent = Agent(
        FunctionModel(answer),
        toolsets=[toolset],
        capabilities=[AuditCapability(audit)],
        deps_type=AgentDeps,
    )
    await agent.run("go", deps=_impersonating(member, other))

    assert offered == [[], []]
    assert (audit.events, wire.requests) == ([], [])


@pytest.mark.django_db(transaction=True)
async def test_connector_auth_refuses_an_impersonated_run_before_the_store(
    member: Any, other: Any
) -> None:
    store = _Store({**TOKENS, "other": "other-token"})
    auth = connector_auth(TenantConnector(name="mine"), store)

    with pytest.raises(ConnectorNotConnectedError, match="^mine: nobody's connector is used"):
        await auth(SimpleNamespace(deps=_impersonating(member, other)))

    assert store.asked == []
