from __future__ import annotations

from dataclasses import KW_ONLY, dataclass, replace
from typing import Any

from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.tools import RunContext, ToolDefinition

from django_spec_agents.child_sessions.types.child_session_tool_names import (
    CHILD_SESSION_TOOL_NAMES,
)
from django_spec_agents.persistence.types.thread_ref import ThreadRef
from django_spec_agents.types.self_gated_metadata_key import SELF_GATED_METADATA_KEY


@dataclass
class ChildLineage(AbstractCapability[Any]):
    """Where a child run sits in its tree, and the tools its parent had: composed into the child.

    ``depth`` counts from the root thread at 0. The child sees only the tools named in
    ``tools`` beside the child-session tools, so it is never wider than its parent, and
    a tool named in ``gated`` asks for approval in the child as it did in the parent, on
    top of the child mount's own guards. ``tools`` is ``None`` for work handed to a named
    agent, which sees its own mount's tools, and ``parent`` is ``None`` when no thread waits
    for the report.
    """

    root: ThreadRef
    parent: ThreadRef | None
    depth: int
    tools: frozenset[str] | None
    gated: frozenset[str] = frozenset()
    _: KW_ONLY
    id: str | None = "child_session_lineage"

    async def prepare_tools(
        self, ctx: RunContext[Any], tool_defs: list[ToolDefinition]
    ) -> list[ToolDefinition]:
        if self.tools is not None:
            allowed = self.tools | CHILD_SESSION_TOOL_NAMES
            tool_defs = [d for d in tool_defs if d.name in allowed]
        return [_gate(d, self.gated) for d in tool_defs]


def _gate(tool_def: ToolDefinition, gated: frozenset[str]) -> ToolDefinition:
    gates_itself = (tool_def.metadata or {}).get(SELF_GATED_METADATA_KEY)
    if tool_def.name in gated and tool_def.kind == "function" and not gates_itself:
        return replace(tool_def, kind="unapproved")
    return tool_def


__all__ = ["ChildLineage"]
