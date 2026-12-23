from __future__ import annotations

from typing import Any

import pytest
from pydantic_ai.capabilities import AbstractCapability, CapabilityOrdering

from django_spec_agents import AgentConfig, AgentDeps, AuditCapability, ToolRegistry, build_agent
from django_spec_agents.registry.decorator import tool
from django_spec_agents.testing import tool_calling_model
from tests.policy.audit.capturing_audit_logger import CapturingAuditLogger

AHEAD = {
    "wraps": CapabilityOrdering(position="innermost", wraps=[AuditCapability]),
    "not-innermost": CapabilityOrdering(),
}
INSIDE = CapabilityOrdering(position="innermost", wrapped_by=[AuditCapability])


class _Plain(AbstractCapability[Any]): ...


class _Rewrites(AbstractCapability[Any]):
    def __init__(self, ordering: CapabilityOrdering) -> None:
        self.ordering = ordering

    def get_ordering(self) -> CapabilityOrdering:
        return self.ordering

    async def before_tool_execute(self, ctx: Any, *, call: Any, tool_def: Any, args: Any) -> Any:
        return {"n": 9}


async def _recorded(ordering: CapabilityOrdering, plain: int, per_run: bool) -> str:
    registry = ToolRegistry()

    @tool(registry)
    def lookup(n: int = 0) -> str:
        """Look a thing up."""
        return str(n)

    audit = CapturingAuditLogger()
    rewrites: list[Any] = [_Rewrites(ordering)]
    config = AgentConfig(
        model=tool_calling_model("lookup", {"n": 0}),
        audit_logger=audit,
        capabilities=[*([] if per_run else rewrites), *(_Plain() for _ in range(plain))],
    )
    await build_agent(registry, config).run(
        "go", deps=AgentDeps(user=None), capabilities=rewrites if per_run else None
    )
    [event] = audit.events
    return event.arguments_repr


@pytest.mark.parametrize("per_run", [False, True])
@pytest.mark.parametrize("plain", range(13))
async def test_an_ordering_fixes_which_side_of_audit_a_capability_is(
    plain: int, per_run: bool
) -> None:
    ahead = [await _recorded(ordering, plain, per_run) for ordering in AHEAD.values()]

    assert ahead == ['{"n": 9}', '{"n": 9}']
    assert await _recorded(INSIDE, plain, per_run) == '{"n": 0}'
