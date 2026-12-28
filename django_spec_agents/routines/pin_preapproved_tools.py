from __future__ import annotations

from collections.abc import Iterable

from pydantic_ai.tools import ToolDefinition

from django_spec_agents.policy.guard.tool_guard import ToolGuard
from django_spec_agents.routines.invalid_routine_error import InvalidRoutineError
from django_spec_agents.routines.types.preapproved_tool import PreapprovedTool
from django_spec_agents.types.connector_metadata_key import CONNECTOR_METADATA_KEY


def pin_preapproved_tools(
    guard: ToolGuard, tool_defs: Iterable[ToolDefinition], names: Iterable[str]
) -> tuple[PreapprovedTool, ...]:
    """Grant `names`, each pinned to `guard.requires_approval` of its definition as it is now.

    Raises `InvalidRoutineError` for a name none of `tool_defs` carries, so a typo is never
    recorded as a grant, and for a connector's tool, which only a person approves.
    """
    by_name = {tool_def.name: tool_def for tool_def in tool_defs}
    wanted = tuple(names)
    unknown = sorted(set(wanted) - set(by_name))
    if unknown:
        raise InvalidRoutineError(
            f"The agent offers no tool named {', '.join(unknown)}.",
            field="preapproved_tools",
            code="tool_unknown",
            params={"tools": unknown},
        )
    remote = sorted(n for n in set(wanted) if CONNECTOR_METADATA_KEY in (by_name[n].metadata or {}))
    if remote:
        raise InvalidRoutineError(
            f"A routine cannot preapprove a connector's tool: {', '.join(remote)}.",
            field="preapproved_tools",
            code="tool_not_grantable",
            params={"tools": remote},
        )
    return tuple(
        PreapprovedTool(name=name, destructive=guard.requires_approval(by_name[name]))
        for name in wanted
    )
