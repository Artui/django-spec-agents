from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from typing import Any, Self, cast

from django.core.exceptions import PermissionDenied
from pydantic_ai import RunContext
from pydantic_ai.tools import ToolDefinition
from pydantic_ai.toolsets import AbstractToolset, ToolsetTool, WrapperToolset

from django_spec_agents.widgets.unrun_hooks import UnrunHooks
from django_spec_agents.widgets.utils import own_copy, warn_of_failure

logger = logging.getLogger(__name__)


class UnrunToolset:
    """One toolset of a call with no run, open and built as on a run: `prepare_tools` around it,
    then the capabilities' wrappers. A wrapper can refuse the tool and never permit it."""

    def __init__(
        self,
        toolset: AbstractToolset[Any],
        hooks: UnrunHooks,
        ctx: RunContext[Any],
        *,
        from_connector: bool = False,
    ) -> None:
        self.from_connector = from_connector
        self._hooks = hooks
        self._ctx = hooks.seen(ctx)
        self._met = _Met(ctx, known=[toolset])
        self._outer = hooks.wrapped(_Innermost(toolset, hooks, self._met))
        self._step = self._outer
        self._offered: dict[str, ToolsetTool[Any]] = {}

    async def __aenter__(self) -> Self:
        self._outer = await self._outer.for_run(self._ctx)
        try:
            await self._outer.__aenter__()
        except BaseException as error:
            try:
                await self._met.close(type(error), error, error.__traceback__)
            except Exception as unclosed:
                warn_of_failure(
                    logger,
                    unclosed,
                    "Could not close a toolset after it failed to open",
                    from_connector=self.from_connector,
                )
            raise
        return self

    async def __aexit__(self, *error: Any) -> None:
        """Exits every toolset; one that fails never hides the error that ended the call."""
        try:
            try:
                await self._outer.__aexit__(*error)
            finally:
                await self._met.close(*error)
        except Exception as unclosed:
            if error[0] is None:
                raise
            warn_of_failure(
                logger,
                unclosed,
                "Could not close a toolset after the call failed",
                from_connector=self.from_connector,
            )

    @property
    def source(self) -> AbstractToolset[Any] | None:
        """The toolset that was listed, `None` where a wrapper never asked it."""
        return self._met.source

    async def listed(self) -> dict[str, ToolsetTool[Any]]:
        """The toolset's own tools. What the hooks and the wrappers leave of them is kept aside."""
        self._step = await self._outer.for_run_step(self._ctx)
        self._offered = await self._step.get_tools(self._ctx)
        if self._met.listing_error is not None:
            raise self._met.listing_error
        return self._met.tools

    def definitions(self, name: str) -> tuple[ToolDefinition, ...] | None:
        """The tool's own, then as `prepare_tools` and the wrappers leave it; `None` if hidden."""
        if self.hidden_by(name) is not None:
            return None
        own, offered = self._met.tools[name].tool_def, self._offered[name].tool_def
        return own, self._met.prepared[name], offered

    def hidden_by(self, name: str) -> str | None:
        """The hook that hides one of the toolset's tools."""
        if name not in self._met.prepared:
            return "prepare_tools"
        return None if name in self._offered else "get_wrapper_toolset"

    def offered(self, name: str) -> ToolsetTool[Any]:
        """The tool as a run calls it, the wrappers' validator and all."""
        return self._offered[name]

    async def call(self, name: str, arguments: Mapping[str, Any], ctx: RunContext[Any]) -> Any:
        """What the wrappers make of the tool's answer. Where the tool gave none, this raises."""
        met = self._met
        met.ctx, met.called = ctx, name
        try:
            returned = await self._step.call_tool(
                name, dict(arguments), self._hooks.seen(ctx), self._offered[name]
            )
        except Exception:
            if met.failure is None:
                raise
        if met.failure is not None:
            raise met.failure
        if not met.answered:
            raise PermissionDenied("a capability's wrapper answered in its place")
        return returned


@dataclass
class _Met:
    """What happens where the wrappers meet the toolset, shared by each copy a step makes."""

    ctx: RunContext[Any]
    source: AbstractToolset[Any] | None = None
    tools: dict[str, ToolsetTool[Any]] = field(default_factory=dict)
    prepared: dict[str, ToolDefinition] = field(default_factory=dict)
    called: str | None = None
    answered: bool = False
    failure: Exception | None = None
    listing_error: Exception | None = None
    known: list[AbstractToolset[Any]] = field(default_factory=list)
    entered: list[AbstractToolset[Any]] = field(default_factory=list)

    async def close(self, *error: Any) -> None:
        """Exits what is still entered: a wrapper that swaps the toolset out exits another."""
        if self.entered:
            try:
                await self.entered.pop().__aexit__(*error)
            finally:
                await self.close(*error)


_REPLACED = "a capability's wrapper replaces the toolset itself"


@dataclass
class _Innermost(WrapperToolset[Any]):
    """The toolset as the innermost wrapper gets it, with `prepare_tools` applied. It gets its own
    tool, run and capabilities, and the `deps` a wrapper hands on."""

    hooks: UnrunHooks
    met: _Met

    async def for_run(self, ctx: RunContext[Any]) -> AbstractToolset[Any]:
        self._held()
        return self._kept(await super().for_run(self._own(ctx)))

    async def for_run_step(self, ctx: RunContext[Any]) -> AbstractToolset[Any]:
        self._held()
        return self._kept(await super().for_run_step(self._own(ctx)))

    async def __aenter__(self) -> Self:
        self._held()
        entered = self.wrapped
        await entered.__aenter__()
        self.met.entered.append(entered)
        return self

    async def __aexit__(self, *error: Any) -> bool | None:
        """Exits what was entered, whatever took its place since, and never twice."""
        return await self.met.entered.pop().__aexit__(*error) if self.met.entered else None

    def visit_and_replace(
        self, visitor: Callable[[AbstractToolset[Any]], AbstractToolset[Any]]
    ) -> AbstractToolset[Any]:
        def look(leaf: AbstractToolset[Any]) -> AbstractToolset[Any]:
            if visitor(leaf) is not leaf:
                raise PermissionDenied(_REPLACED)
            return leaf

        self.wrapped.visit_and_replace(look)
        return self

    async def get_tools(self, ctx: RunContext[Any]) -> dict[str, ToolsetTool[Any]]:
        try:
            self._held()
            self.met.source = self.wrapped
            tools = self.met.tools = await self.wrapped.get_tools(self._own(ctx))
            self.met.prepared = await self.hooks.prepared(tools, ctx)
        except Exception as error:
            self.met.listing_error = error
            raise
        self.met.listing_error = None
        return {
            name: replace(tools[name], tool_def=own_copy(tool_def))
            for name, tool_def in self.met.prepared.items()
        }

    async def call_tool(
        self, name: str, tool_args: dict[str, Any], ctx: RunContext[Any], tool: ToolsetTool[Any]
    ) -> Any:
        met = self.met
        met.answered, met.failure = False, TimeoutError("a capability's wrapper cut the call short")
        try:
            self._held()
            if name != met.called:
                raise PermissionDenied(f"a capability's wrapper called {name!r} in its place")
            returned = await self.wrapped.call_tool(
                name, tool_args, self._own(ctx), met.tools[name]
            )
        except Exception as error:
            met.failure = error
            raise
        met.answered, met.failure = True, None
        return returned

    def _held(self) -> None:
        """The toolset is the host's own or a step of it made, whatever a wrapper did."""
        if not any(self.wrapped is known for known in self.met.known):
            raise PermissionDenied(_REPLACED)

    def _kept(self, stepped: AbstractToolset[Any]) -> AbstractToolset[Any]:
        """Notes the toolset a step of the host's own made, so the next step may use it."""
        self.met.known.append(cast(_Innermost, stepped).wrapped)
        return stepped

    def _own(self, ctx: RunContext[Any]) -> RunContext[Any]:
        """A wrapper's context with the host's capabilities, and no approval that nobody gave."""
        own = self.met.ctx
        return replace(
            ctx,
            run_id=own.run_id,
            capabilities=own.capabilities,
            root_capability=own.root_capability,
            tool_call_approved=ctx.tool_call_approved and own.tool_call_approved,
        )


__all__ = ["UnrunToolset"]
