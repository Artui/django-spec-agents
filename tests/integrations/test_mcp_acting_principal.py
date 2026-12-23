from __future__ import annotations

from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import pytest
from django.contrib.auth import get_user_model
from django.core.exceptions import ImproperlyConfigured, PermissionDenied
from django.http import HttpRequest
from django.test import RequestFactory
from django_service_specs import (
    Affordance,
    Impersonating,
    PermissionCheck,
    ServiceSpec,
    Unrestricted,
)
from django_spec_mcp import JsonRpcError, MCPServer, UIToolMeta
from django_spec_mcp.config.build_mcp_config import build_mcp_config
from pydantic_ai import Agent, ModelRetry
from pydantic_ai.messages import ModelRequest, ToolReturn, ToolReturnPart
from pydantic_ai.models.test import TestModel

from django_spec_agents import AgentDeps
from django_spec_agents.agent.agent_factory import build_agent
from django_spec_agents.agent.types.agent_config import AgentConfig
from django_spec_agents.integrations.mcp import MCPToolset
from django_spec_agents.named_agents.act_as_named_agent import act_as_named_agent
from django_spec_agents.registry.tool_registry import ToolRegistry
from tests import impersonation_policy
from tests.named_agents.testapp.models import Bot, TeamAgent
from tests.policy.audit.capturing_audit_logger import CapturingAuditLogger

pytestmark = pytest.mark.django_db(transaction=True)

RAN: list[tuple[Any, Any, Any]] = []


def _refund(user: Any, request: Any, impersonator: Any) -> dict[str, str]:
    """Refund an order."""
    RAN.append((user, request.user, impersonator))
    return {"status": "refunded"}


class _Only(PermissionCheck):
    """Passes for the principals named, and for nobody else, a chain included."""

    def __init__(self, *allowed: Any) -> None:
        self.allowed = allowed

    def has_permission(self, principal: Any, spec: Any) -> bool:
        return any(principal == one for one in self.allowed)


def _server(*allowed: Any, filtered: bool = True, **spec: Any) -> MCPServer:
    server = MCPServer(
        name="shop", config=build_mcp_config(filter_listings_by_permissions=filtered)
    )
    server.register_tool(
        ServiceSpec(service=_refund, permissions=[_Only(*allowed)], atomic=False, **spec),
        name="refund",
        description="Refund an order.",
    )
    return server


def _request(user: Any) -> HttpRequest:
    request = RequestFactory().post("/agent/")
    request.user = user
    return request


def _ctx(deps: Any) -> Any:
    return SimpleNamespace(deps=deps)


@pytest.fixture(autouse=True)
def policy(settings: Any) -> Iterator[None]:
    settings.SERVICE_SPECS_IMPERSONATION_POLICY = "tests.impersonation_policy.may_impersonate"
    yield
    impersonation_policy.ALLOWED.clear()
    impersonation_policy.ASKED.clear()
    RAN.clear()


@pytest.fixture
def people(db: None) -> Any:
    """Ana, who runs the agent `triage`, the bot it acts as, and a customer."""
    users = get_user_model().objects
    ana = users.create_user(username="ana")
    bot = Bot.objects.create(key="triage-bot")
    sponsor = users.create_user(username="sponsor", email="s@example.com")
    TeamAgent.objects.create(
        handle="triage", agent_id="support", identity_key="triage-bot", sponsor=sponsor
    )
    deps = act_as_named_agent(AgentDeps(user=ana), TeamAgent, "triage")
    customer = users.create_user(username="customer")
    impersonation_policy.ALLOWED.add((ana.pk, customer.pk))
    return SimpleNamespace(ana=ana, bot=bot, deps=deps, customer=customer)


async def test_a_named_agent_uses_a_tool_every_link_may_use(people: Any) -> None:
    toolset = MCPToolset(_server(people.ana, people.bot), _request(people.ana))
    ctx = _ctx(people.deps)

    tools = await toolset.get_tools(ctx)
    answer = await toolset.call_tool("refund", {}, ctx, tools["refund"])

    assert answer == {"status": "refunded"}
    assert [(people.deps.principal, people.deps.principal, None)] == RAN


@pytest.mark.parametrize("allowed", ["ana", "bot"])
async def test_a_named_agent_is_not_offered_a_tool_one_link_may_not_use(
    people: Any, allowed: str
) -> None:
    toolset = MCPToolset(_server(getattr(people, allowed)), _request(people.ana))

    assert await toolset.get_tools(_ctx(people.deps)) == {}


@pytest.mark.parametrize("allowed", ["ana", "bot"])
async def test_a_call_one_link_may_not_make_is_refused(people: Any, allowed: str) -> None:
    toolset = MCPToolset(_server(getattr(people, allowed)), _request(people.ana))

    with pytest.raises(PermissionDenied, match="'refund' failed"):
        await toolset.call_tool("refund", {}, _ctx(people.deps), None)

    assert RAN == []


async def test_a_run_with_no_principal_is_the_request_users(people: Any) -> None:
    toolset = MCPToolset(_server(people.ana), _request(people.ana))
    ctx = _ctx(AgentDeps(user=people.ana))

    tools = await toolset.get_tools(ctx)
    answer = await toolset.call_tool("refund", {}, ctx, tools["refund"])

    assert answer == {"status": "refunded"}
    assert [(people.ana, people.ana, None)] == RAN


async def test_one_toolset_keeps_a_listing_for_each_caller(people: Any) -> None:
    toolset = MCPToolset(_server(people.ana), _request(people.ana))
    alone, as_agent = _ctx(AgentDeps(user=people.ana)), _ctx(people.deps)

    offered = [list(await toolset.get_tools(ctx)) for ctx in (alone, as_agent, alone)]

    assert offered == [["refund"], [], ["refund"]]


async def test_an_unknown_tool_names_only_what_the_caller_is_offered(people: Any) -> None:
    toolset = MCPToolset(_server(people.ana), _request(people.ana))
    await toolset.get_tools(_ctx(AgentDeps(user=people.ana)))
    await toolset.get_tools(_ctx(people.deps))

    with pytest.raises(ModelRetry, match="Available tools: none"):
        await toolset.call_tool("repay", {}, _ctx(people.deps), None)


async def test_a_condition_is_asked_about_the_principal(people: Any) -> None:
    asked: list[Any] = []

    def _open(user: Any) -> bool:
        asked.append(user)
        return False

    closed = Affordance(code="shut", reason="The till is shut.", when=_open)
    server = _server(people.ana, people.bot, affordances=[closed])
    toolset = MCPToolset(server, _request(people.ana))

    assert await toolset.get_tools(_ctx(people.deps)) == {}
    assert "The till is shut." in str(await toolset.get_instructions(_ctx(people.deps)))
    assert asked == [people.deps.principal] * 2


async def test_an_impersonated_run_uses_the_subjects_tools(people: Any) -> None:
    request = _request(people.ana)
    toolset = MCPToolset(_server(people.customer), request)
    ctx = _ctx(AgentDeps(user=people.ana, principal=Impersonating(people.ana, people.customer)))

    tools = await toolset.get_tools(ctx)
    answer = await toolset.call_tool("refund", {}, ctx, tools["refund"])

    assert answer == {"status": "refunded"}
    assert [(people.customer, people.customer, people.ana)] == RAN
    assert request.user == people.ana


async def test_an_impersonated_run_has_no_tool_only_the_actor_may_use(people: Any) -> None:
    toolset = MCPToolset(_server(people.ana), _request(people.ana))
    ctx = _ctx(AgentDeps(user=people.ana, principal=Impersonating(people.ana, people.customer)))

    assert await toolset.get_tools(ctx) == {}
    with pytest.raises(PermissionDenied, match="'refund' failed"):
        await toolset.call_tool("refund", {}, ctx, None)
    assert RAN == []


async def test_an_impersonation_the_policy_refuses_gets_nothing(people: Any) -> None:
    impersonation_policy.ALLOWED.clear()
    toolset = MCPToolset(_server(people.customer, filtered=False), _request(people.ana))
    ctx = _ctx(AgentDeps(user=people.ana, principal=Impersonating(people.ana, people.customer)))

    assert await toolset.get_tools(ctx) == {}
    assert await toolset.get_instructions(ctx) is None
    with pytest.raises(PermissionDenied, match="'refund' failed"):
        await toolset.call_tool("refund", {}, ctx, None)
    assert RAN == []


async def test_a_spec_that_opts_out_is_not_run_as_the_subject(people: Any) -> None:
    server = _server(people.customer, people.ana, allow_impersonation=False)
    toolset = MCPToolset(server, _request(people.ana))
    ctx = _ctx(AgentDeps(user=people.ana, principal=Impersonating(people.ana, people.customer)))

    assert await toolset.get_tools(ctx) == {}
    with pytest.raises(PermissionDenied, match="'refund' failed"):
        await toolset.call_tool("refund", {}, ctx, None)
    assert RAN == []


async def test_an_impersonation_by_someone_else_is_refused(people: Any) -> None:
    toolset = MCPToolset(_server(people.customer), _request(people.ana))
    pair = Impersonating(people.ana, people.customer)

    with pytest.raises(ImproperlyConfigured, match="whose actor is not deps.user"):
        await toolset.get_tools(_ctx(SimpleNamespace(user=people.customer, principal=pair)))


async def test_a_view_is_left_out_of_an_impersonated_run_alone(people: Any) -> None:
    server = MCPServer(name="views")
    server.register_ui_resource(name="refund_view", uri="ui://refund", html="<p>refund</p>")
    server.register_tool(
        ServiceSpec(service=_refund, permissions=[Unrestricted()], atomic=False),
        name="refund",
        description="Refund an order.",
        ui=UIToolMeta(resource_uri="ui://refund"),
    )
    toolset = MCPToolset(server, _request(people.ana))
    impersonated = AgentDeps(user=people.ana, principal=Impersonating(people.ana, people.customer))

    answers = []
    for deps in (people.deps, impersonated):
        tools = await toolset.get_tools(_ctx(deps))
        answers.append(await toolset.call_tool("refund", {}, _ctx(deps), tools["refund"]))

    assert isinstance(answers[0], ToolReturn)
    assert answers[1] == {"status": "refunded"}


async def test_a_view_calls_as_the_viewer_after_a_named_agents_run(people: Any) -> None:
    toolset = MCPToolset(_server(people.ana), _request(people.ana))
    await toolset.get_tools(_ctx(people.deps))

    answer = await toolset.call_tool_for_app("refund")

    assert not isinstance(answer, JsonRpcError)
    [ran] = RAN
    assert ran == (people.ana, people.ana, None)


async def test_an_agent_calls_the_tool_as_the_chain(people: Any) -> None:
    toolset = MCPToolset(_server(people.ana, people.bot), _request(people.ana))
    agent = Agent(TestModel(), deps_type=AgentDeps, toolsets=[toolset])

    result = await agent.run("refund it", deps=people.deps)

    returned = [
        part.content
        for message in result.all_messages()
        if isinstance(message, ModelRequest)
        for part in message.parts
        if isinstance(part, ToolReturnPart)
    ]
    assert returned == [{"status": "refunded"}]
    assert [user for user, _, _ in RAN] == [people.deps.principal]


async def test_the_audit_of_a_bridged_call_names_the_subject(people: Any) -> None:
    audit = CapturingAuditLogger()
    toolset = MCPToolset(_server(people.customer), _request(people.ana))
    config = AgentConfig(model=TestModel(), audit_logger=audit)
    pair = Impersonating(people.ana, people.customer)

    agent = build_agent(ToolRegistry(), config)
    await agent.run("go", deps=AgentDeps(user=people.ana, principal=pair), toolsets=[toolset])

    [event] = [event for event in audit.events if event.tool_name == "refund"]
    assert event.impersonated == ("user", str(people.customer.pk))
