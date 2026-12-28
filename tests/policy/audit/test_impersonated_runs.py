from __future__ import annotations

import logging
from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import pytest
from django_service_specs import ActingFor, Impersonating, ServiceSpec
from pydantic_ai import Agent, RunContext
from pydantic_ai.models.test import TestModel

from django_spec_agents import AgentDeps, LoggingAuditLogger
from django_spec_agents.agent.agent_factory import build_agent
from django_spec_agents.agent.types.agent_config import AgentConfig
from django_spec_agents.integrations.build_spec_capability import build_spec_capability
from django_spec_agents.registry.decorator import tool
from django_spec_agents.registry.tool_registry import ToolRegistry
from tests import impersonation_policy
from tests.policy.audit.capturing_audit_logger import CapturingAuditLogger
from tests.spec_tools.kernel_specs import allow

STAFF = SimpleNamespace(pk=1, is_active=True)
CUSTOMER = SimpleNamespace(pk=42, is_active=True)


@pytest.fixture(autouse=True)
def policy(settings: Any) -> Iterator[None]:
    settings.SERVICE_SPECS_IMPERSONATION_POLICY = "tests.impersonation_policy.may_impersonate"
    impersonation_policy.ALLOWED.add((1, 42))
    yield
    impersonation_policy.ALLOWED.clear()
    impersonation_policy.ASKED.clear()


def _orders(user: Any) -> str:
    """Read the orders."""
    return "none"


def _close(user: Any) -> str:
    """Close the account, as a delete leaves the instance."""
    user.pk = None
    return "closed"


def _agent(sink: Any, service: Any = _orders) -> Agent[AgentDeps, Any]:
    spec = ServiceSpec(service=service, permissions=allow(), atomic=False)
    capability = build_spec_capability({"orders": spec})
    config = AgentConfig(model=TestModel(), capabilities=[capability], audit_logger=sink)
    return build_agent(ToolRegistry(), config)


async def test_a_spec_tools_record_names_the_subject_on_the_log_line(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO, logger="test_logger.impersonated")
    deps = AgentDeps(user=STAFF, principal=Impersonating(STAFF, CUSTOMER))

    await _agent(LoggingAuditLogger("test_logger.impersonated")).run("go", deps=deps)

    [line] = [r.message for r in caplog.records if r.name == "test_logger.impersonated"]
    assert line.startswith("tool=orders ")
    assert line.endswith(" user=1 clearance=not_needed impersonated=user:42")


@pytest.mark.parametrize("allowed", [True, False], ids=["runs", "is-refused"])
async def test_a_spec_tools_event_names_the_subject_and_no_chain(allowed: bool) -> None:
    if not allowed:
        impersonation_policy.ALLOWED.clear()
    audit = CapturingAuditLogger()
    deps = AgentDeps(user=STAFF, principal=Impersonating(STAFF, CUSTOMER))

    await _agent(audit).run("go", deps=deps)

    [event] = audit.events
    assert (event.tool_name, event.success) == ("orders", allowed)
    assert (event.user_id, event.impersonated, event.chain) == ("1", ("user", "42"), None)


async def test_a_function_tools_event_names_the_subject_though_it_acts_as_the_actor() -> None:
    audit, registry, acted = CapturingAuditLogger(), ToolRegistry(), []

    @tool(registry)
    def ping(ctx: RunContext[AgentDeps]) -> str:
        """Ping."""
        acted.append(ctx.deps.user)
        return "pong"

    deps = AgentDeps(user=STAFF, principal=Impersonating(STAFF, CUSTOMER))
    agent = build_agent(registry, AgentConfig(model=TestModel(), audit_logger=audit))

    await agent.run("go", deps=deps)

    assert acted == [STAFF]
    [event] = audit.events
    assert (event.tool_name, event.user_id) == ("ping", "1")
    assert event.impersonated == ("user", "42")


async def test_the_subject_is_read_before_a_tool_that_deletes_them() -> None:
    audit = CapturingAuditLogger()
    customer = SimpleNamespace(pk=42, is_active=True)
    deps = AgentDeps(user=STAFF, principal=Impersonating(STAFF, customer))

    await _agent(audit, _close).run("go", deps=deps)

    assert customer.pk is None
    assert audit.events[0].impersonated == ("user", "42")


@pytest.mark.parametrize(
    "deps",
    [
        AgentDeps(user=STAFF),
        AgentDeps(
            user=CUSTOMER,
            principal=ActingFor((STAFF, CUSTOMER)),
            chain=(("agent", "triage"), ("user", "42")),
        ),
    ],
    ids=["as-its-user", "as-a-named-agent"],
)
async def test_any_other_runs_event_names_no_subject(deps: AgentDeps) -> None:
    audit = CapturingAuditLogger()

    await _agent(audit).run("go", deps=deps)

    [event] = audit.events
    assert (event.success, event.impersonated) == (True, None)
