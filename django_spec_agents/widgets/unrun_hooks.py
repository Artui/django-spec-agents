from __future__ import annotations

from collections.abc import Iterable, Mapping
from copy import copy
from dataclasses import fields, replace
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
from pydantic_ai.toolsets import ToolsetTool

from django_spec_agents.policy.audit.audit_capability import AuditCapability, _Execution
from django_spec_agents.widgets.utils import capabilities_by_key


class UnrunHooks:
    """The two hooks a call with no run gets, `prepare_tools` and `before_tool_execute`, in a
    run's order. `for_run` gives each call its own instances, so no state passes between two."""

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
        given = [_copied(tool.tool_def) for tool in tools.values()]
        left = await self._capability.prepare_tools(self._seen(ctx), given)
        prepared = {tool_def.name: tool_def for tool_def in left}
        if new := sorted(prepared.keys() - tools.keys()):
            raise ValueError(f"a capability's `prepare_tools` added or renamed {new}")
        return prepared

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
                self._seen(ctx), call=call, tool_def=tool_def, args=validated
            )
        )

    def _seen(self, ctx: RunContext[Any]) -> RunContext[Any]:
        """The context a hook gets: this call's own instances, under a run id no run has."""
        return replace(
            ctx, run_id=self._run_id, capabilities=self._known, root_capability=self._capability
        )


def _copied(tool_def: ToolDefinition) -> ToolDefinition:
    """A definition whose every field is its own, so a hook's edit in place stays in it."""
    own = {
        field.name: copy(_containers(getattr(tool_def, field.name))) for field in fields(tool_def)
    }
    return replace(tool_def, **own)


def _containers(value: Any) -> Any:
    """The containers of a value, copied; any other object in them, a lock say, is left alone."""
    if isinstance(value, dict):
        return {key: _containers(item) for key, item in value.items()}
    if isinstance(value, set):
        return set(value)
    if isinstance(value, list):
        return [_containers(item) for item in value]
    if type(value) is tuple:
        return tuple(_containers(item) for item in value)
    return value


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


def _stand_in(capability: AbstractCapability[Any]) -> AbstractCapability[Any]:
    """What runs in its place: nothing for a function, also for one inside a wrapper."""
    if isinstance(capability, DynamicCapability):
        return Capability()
    if isinstance(capability, AuditCapability):
        return _Unrecorded(capability)
    if isinstance(capability, WrapperCapability):
        wrapped = capability.wrapped.visit_and_replace(_stand_in)
        assert wrapped is not None
        if wrapped is not capability.wrapped:
            capability = copy(capability)
            capability.wrapped = wrapped
    return capability


__all__ = ["UnrunHooks"]
