from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import asdict, replace
from typing import Any

from pydantic_ai import DeferredToolRequests, DeferredToolResults
from pydantic_ai.models.test import TestModel

from django_spec_agents import AgentDeps, AuditEvent, GrantedApprovals, LoggingAuditLogger
from django_spec_agents.agent.agent_factory import build_agent
from django_spec_agents.agent.types.agent_config import AgentConfig
from django_spec_agents.policy.guard.types.tool_guard_config import ToolGuardConfig
from django_spec_agents.registry.decorator import tool
from django_spec_agents.registry.tool_registry import ToolRegistry
from tests.policy.audit.capturing_audit_logger import CapturingAuditLogger

_FIELDS_OF_0_70_0 = [
    "tool_name",
    "arguments_repr",
    "duration_ms",
    "success",
    "error",
    "result_size",
    "organization_id",
    "target_type",
    "target_id",
    "ip_address",
    "answered_by",
    "connector_id",
    "connector_host",
    "started_by",
    "chain",
    "impersonated",
]


def _agent(sink: Any, *, gated: bool, capabilities: Sequence[Any] = ()) -> Any:
    registry = ToolRegistry()

    @tool(registry, destructive=gated)
    def delete_order(order_id: int) -> str:
        """Delete an order."""
        return "deleted"

    config = AgentConfig(
        model=TestModel(),
        audit_logger=sink,
        tool_guard=ToolGuardConfig(enabled=True),
        capabilities=list(capabilities),
    )
    return build_agent(registry, config)


async def _approved_by_a_person(sink: Any) -> None:
    agent, deps = _agent(sink, gated=True), AgentDeps(user=None)
    asked = await agent.run("go", deps=deps)
    assert isinstance(asked.output, DeferredToolRequests)
    approvals: dict[str, Any] = {call.tool_call_id: True for call in asked.output.approvals}
    await agent.run(
        message_history=asked.all_messages(),
        deferred_tool_results=DeferredToolResults(approvals=approvals),
        deps=deps,
    )


async def test_a_call_a_person_approved_says_so_and_names_no_one_else() -> None:
    audit = CapturingAuditLogger()

    await _approved_by_a_person(audit)

    [event] = audit.events
    assert (event.clearance, event.answered_by) == ("approved", None)


async def test_a_call_that_asked_nobody_says_no_approval_was_needed() -> None:
    audit = CapturingAuditLogger()

    await _agent(audit, gated=False).run("go", deps=AgentDeps(user=None))

    [event] = audit.events
    assert (event.clearance, event.answered_by) == ("not_needed", None)


async def test_an_approval_given_in_the_persons_place_names_who_gave_it() -> None:
    audit = CapturingAuditLogger()
    grant = GrantedApprovals(["delete_order"], "routine:7")

    await _agent(audit, gated=True, capabilities=[grant]).run("go", deps=AgentDeps(user=None))

    [event] = audit.events
    assert (event.clearance, event.answered_by) == ("approved", "routine:7")


class _LoggerOf0700:
    """A sink as one was written for 0.70.0: named columns, a JSON copy and a filled tenant."""

    def __init__(self) -> None:
        self.rows: list[dict[str, Any]] = []
        self.shipped: list[str] = []

    def record(self, event: AuditEvent) -> None:
        event = replace(event, organization_id="acme")
        self.rows.append({name: getattr(event, name) for name in _FIELDS_OF_0_70_0})
        self.shipped.append(json.dumps(asdict(event)))


async def test_a_logger_written_for_0_70_0_records_as_it_did() -> None:
    sink = _LoggerOf0700()

    await _approved_by_a_person(sink)

    [row] = sink.rows
    assert (row["tool_name"], row["success"], row["organization_id"]) == (
        "delete_order",
        True,
        "acme",
    )
    assert (row["answered_by"], row["chain"], row["impersonated"]) == (None, None, None)
    assert {name: json.loads(sink.shipped[0])[name] for name in _FIELDS_OF_0_70_0} == row


def test_an_event_built_by_position_as_in_0_70_0_means_the_same() -> None:
    values = [f"value of {name}" for name in _FIELDS_OF_0_70_0]

    event = asdict(AuditEvent(*values))  # type: ignore[arg-type]

    assert [event.pop(name) for name in _FIELDS_OF_0_70_0] == values
    assert set(event.values()) == {None}


async def test_a_logger_that_redacts_the_arguments_keeps_the_rest_of_the_line(caplog: Any) -> None:
    class RedactingAuditLogger(LoggingAuditLogger):
        def record(self, event: AuditEvent) -> None:
            super().record(replace(event, arguments_repr="[redacted]"))

    caplog.set_level("INFO", logger="test_logger.redacting")

    await _approved_by_a_person(RedactingAuditLogger("test_logger.redacting"))

    [line] = [r.message for r in caplog.records if r.name == "test_logger.redacting"]
    assert line.startswith("tool=delete_order ")
    assert line.endswith(" args=[redacted] clearance=approved")
    assert "order_id" not in line
