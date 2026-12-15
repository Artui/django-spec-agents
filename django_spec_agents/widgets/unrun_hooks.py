from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from copy import copy
from dataclasses import replace
from typing import Any, cast
from uuid import uuid4

from pydantic_ai import RunContext
from pydantic_ai.capabilities import (
    AbstractCapability,
    AgentCapability,
    Capability,
    CombinedCapability,
    DynamicCapability,
    WrapperCapability,
)
from pydantic_ai.messages import ToolCallPart
from pydantic_ai.tools import ToolDefinition
from pydantic_ai.toolsets import AbstractToolset, ToolsetTool

from django_spec_agents.policy.audit.audit_capability import AuditCapability, _Execution
from django_spec_agents.widgets.utils import capabilities_by_key, own_copy


class UnrunHooks:
    """What a call with no run gets of the capabilities, in a run's order: `prepare_tools`,
    `before_tool_execute` and `get_wrapper_toolset`. `for_run` makes each call's own instances."""

    def __init__(
        self, capability: AbstractCapability[Any], run_id: str, *, given: bool = True
    ) -> None:
        self._capability = capability
        self._run_id = run_id
        self._given = given
        self._known = capabilities_by_key([capability])

    @classmethod
    async def of(
        cls, capabilities: Iterable[AgentCapability[Any]], ctx: RunContext[Any]
    ) -> UnrunHooks:
        """The hooks of each capability once. One given as a function is left out, never called."""
        given = [one for one in capabilities if isinstance(one, AbstractCapability)]
        parts = {id(part): part for part in CombinedCapability(given).capabilities}
        combined = CombinedCapability(list(parts.values())).visit_and_replace(_stand_in)
        assert combined is not None
        run_id = f"widget-{uuid4().hex}"
        hooks = await combined.for_run(replace(ctx, run_id=run_id))
        return cls(hooks, run_id, given=bool(parts))

    async def prepared(
        self, tools: Mapping[str, ToolsetTool[Any]], ctx: RunContext[Any]
    ) -> dict[str, ToolDefinition]:
        """What the hooks leave of copies of one toolset's tools. As on a run, they add no name."""
        if not self._given:
            return {name: tool.tool_def for name, tool in tools.items()}
        given = [own_copy(tool.tool_def) for tool in tools.values()]
        left = await self._capability.prepare_tools(self.seen(ctx), given)
        prepared = {tool_def.name: tool_def for tool_def in left}
        if new := sorted(prepared.keys() - tools.keys()):
            raise ValueError(f"a capability's `prepare_tools` added or renamed {new}")
        return prepared

    def wrapped(self, toolset: AbstractToolset[Any]) -> AbstractToolset[Any]:
        """The toolset in the capabilities' wrappers, the first outermost."""
        return self._capability.get_wrapper_toolset(toolset) or toolset

    async def arguments(
        self,
        tool_def: ToolDefinition,
        sent: Mapping[str, Any],
        validated: dict[str, Any],
        ctx: RunContext[Any],
    ) -> dict[str, Any]:
        """The arguments the tool runs with, or whatever the hook that stops the call raises."""
        call = ToolCallPart(tool_def.name, dict(sent), tool_call_id=str(ctx.tool_call_id))
        return dict(
            await self._capability.before_tool_execute(
                self.seen(ctx), call=call, tool_def=tool_def, args=validated
            )
        )

    def seen(self, ctx: RunContext[Any]) -> RunContext[Any]:
        """The context a hook gets: this call's own instances, under a run id no run has."""
        return replace(
            ctx, run_id=self._run_id, capabilities=self._known, root_capability=self._capability
        )


class _Unrecorded(WrapperCapability[Any]):
    """Audit with no record to write: its hook needs the one that its `wrap_tool_execute` opens."""

    async def before_tool_execute(
        self,
        ctx: RunContext[Any],
        *,
        call: ToolCallPart,
        tool_def: ToolDefinition,
        args: dict[str, Any],
    ) -> dict[str, Any]:
        audit = cast(AuditCapability, self.wrapped)
        token = audit._execution.set(_Execution())
        try:
            return await audit.before_tool_execute(ctx, call=call, tool_def=tool_def, args=args)
        finally:
            audit._execution.reset(token)


class _Unwrapped(WrapperCapability[Any]):
    """A capability without its toolset wrapper, known and sorted as the one inside."""

    def apply(self, visitor: Callable[[AbstractCapability[Any]], None]) -> None:
        self.wrapped.apply(visitor)

    def get_wrapper_toolset(self, toolset: AbstractToolset[Any]) -> None:
        return None


# Their wrappers change how a model reaches a tool or how a workflow runs it, never who may call it.
_LEFT_OUT = frozenset(
    {
        ("pydantic_ai", "ToolSearch"),
        ("pydantic_ai", "DeferredCapabilityLoader"),
        ("pydantic_ai", "BaseDurabilityCapability"),
        ("pydantic_ai", "DBOSDurability"),
        ("pydantic_ai", "_WrapperToolsetLeafRecorder"),
        ("pydantic_ai_harness", "CodeMode"),
        ("pydantic_ai_harness", "IPythonCodeMode"),
        ("pydantic_ai_harness", "ToolBridge"),
        ("pydantic_ai_harness", "BackgroundTools"),
        ("pydantic_ai_harness", "ReportToolErrors"),
    }
)


def _is_left_out(capability: AbstractCapability[Any]) -> bool:
    """By the class that wraps, named and not imported: a subclass with its own wrapper counts."""
    wraps = next(one for one in type(capability).__mro__ if "get_wrapper_toolset" in vars(one))
    return (wraps.__module__.partition(".")[0], wraps.__name__) in _LEFT_OUT


def _stand_in(capability: AbstractCapability[Any]) -> AbstractCapability[Any]:
    """What runs in its place: nothing for a function, also for one inside a wrapper."""
    if isinstance(capability, DynamicCapability):
        return Capability()
    if isinstance(capability, AuditCapability):
        return _Unrecorded(capability)
    if _is_left_out(capability):
        return _Unwrapped(capability)
    if isinstance(capability, WrapperCapability):
        wrapped = capability.wrapped.visit_and_replace(_stand_in)
        assert wrapped is not None
        if wrapped is not capability.wrapped:
            capability = copy(capability)
            capability.wrapped = wrapped
    return capability


__all__ = ["UnrunHooks"]
