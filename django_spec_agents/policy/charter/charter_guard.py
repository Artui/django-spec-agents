from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterator
from dataclasses import KW_ONLY, dataclass, replace
from decimal import Decimal
from functools import partial
from importlib.util import find_spec
from typing import Any

from asgiref.sync import sync_to_async
from django.core.exceptions import ImproperlyConfigured
from pydantic_ai.capabilities import (
    AbstractCapability,
    CapabilityOrdering,
    CombinedCapability,
    WrapRunHandler,
)
from pydantic_ai.exceptions import ModelRetry, UsageLimitExceeded
from pydantic_ai.messages import ToolCallPart
from pydantic_ai.models import ModelRequestContext
from pydantic_ai.run import AgentRunResult
from pydantic_ai.tools import DeferredToolRequests, RunContext, ToolDefinition

from django_spec_agents.policy.charter.types.agent_charter import AgentCharter
from django_spec_agents.policy.charter.utils import WORK_BUDGET, spent_work_budget
from django_spec_agents.policy.loops.build_detect_loops import build_detect_loops
from django_spec_agents.policy.loops.types.loop_detection_config import LoopDetectionConfig
from django_spec_agents.utils import is_standing_duty

_BUDGET = "named_agent"


@dataclass
class CharterGuard(AbstractCapability[Any]):
    """Holds a named agent's run to its charter, which it reads from ``ctx.deps.charter``.

    In any run of a named agent it sends the model the agent's own instructions, after those of the
    ``Agent``, and counts the spend against the agent's own ceilings and, where a work item's
    budget is enforced, against that: whichever is spent first ends the run. In a
    standing duty, a run for no person, it also offers and runs only the tools the charter names,
    ends a run that loops, and disables the agent after a limit of its own, a loop or too many
    failed runs in a row. ``loop_detection`` sets the thresholds of that loop check, whose action is
    always ``error``; a run for a person has only the mount's own. A standing duty whose deps carry
    no charter, or without the ``[harness]`` extra, is refused with ``ImproperlyConfigured``.

    ``build_agent`` and ``child_lineage_for`` compose it. Add it to an ``Agent`` you build
    yourself; more than one on a run counts once. A run of no named agent is left alone.
    """

    loop_detection: LoopDetectionConfig | None = None
    _: KW_ONLY
    id: str | None = "named_agent_charter"

    async def for_run(self, ctx: RunContext[Any]) -> AbstractCapability[Any]:
        charter = getattr(ctx.deps, "charter", None)
        duty = is_standing_duty(getattr(ctx.deps, "chain", ()))
        if charter is None:
            if duty:
                raise ImproperlyConfigured(
                    "This run acts as a named agent alone and carries no charter. Run it with the "
                    "deps that act_as_stored_chain(deps, conversation, ...) returns."
                )
            return self
        run_id = str(ctx.run_id)
        if run_id in charter.runs:
            return self
        outermost = not charter.runs
        charter.runs.add(run_id)
        guards = [*_spend(charter)]
        if charter.instructions:
            guards.append(_Instructions(charter.instructions))
        if duty:
            guards += [_loops(ctx.agent), _Allowed(charter, id=f"{self.id}_tools")]
            if outermost:
                guards.append(_Settled(charter))
        return CombinedCapability(guards)


@dataclass
class _Instructions(AbstractCapability[Any]):
    """Sends the agent's own instructions, as text that may change."""

    text: str
    _: KW_ONLY
    id: str | None = "named_agent_instructions"

    def get_instructions(self) -> Callable[[], str]:
        """A function: pydantic-ai would put a plain string before the host's functions."""
        return lambda: self.text


@dataclass
class _Allowed(AbstractCapability[Any]):
    """Offers and runs only the tools the charter names, native ones by their kind."""

    charter: AgentCharter
    _: KW_ONLY
    id: str | None

    def get_ordering(self) -> CapabilityOrdering:
        """Innermost, so it filters what every capability that is not innermost has added."""
        return CapabilityOrdering(position="innermost")

    async def prepare_tools(
        self, ctx: RunContext[Any], tool_defs: list[ToolDefinition]
    ) -> list[ToolDefinition]:
        return [tool for tool in tool_defs if tool.name in self.charter.tools]

    async def before_model_request(
        self, ctx: RunContext[Any], request_context: ModelRequestContext
    ) -> ModelRequestContext:
        asked = request_context.model_request_parameters
        request_context.model_request_parameters = replace(
            asked,
            function_tools=[t for t in asked.function_tools if t.name in self.charter.tools],
            native_tools=[t for t in asked.native_tools if t.kind in self.charter.tools],
        )
        return request_context

    async def before_tool_execute(
        self, ctx: RunContext[Any], *, call: ToolCallPart, tool_def: ToolDefinition, args: Any
    ) -> Any:
        """A tool that another capability's toolset wrapper adds never reaches `prepare_tools`."""
        if tool_def.name not in self.charter.tools:
            raise ModelRetry(f"The charter of {self.charter.handle!r} does not name this tool.")
        return args


@dataclass
class _Settled(AbstractCapability[Any]):
    """Tells the agent's row how a standing duty's run ended."""

    charter: AgentCharter
    _: KW_ONLY
    id: str | None = "named_agent_settled"

    async def wrap_run(
        self, ctx: RunContext[Any], *, handler: WrapRunHandler
    ) -> AgentRunResult[Any]:
        try:
            result = await handler()
        except asyncio.CancelledError:
            remaining = ctx.remaining_time()
            if remaining is not None and remaining <= 0:
                await self._settle("The run passed its time limit.", False)
            raise
        except Exception as error:
            stop = _stops(error)
            # Earlier runs may have spent the money: a duty refused at once did not run away.
            if ctx.usage.requests or not (stop or spent_work_budget(error)):
                await self._settle(_reason_for(error, stop), stop)
            raise
        if not isinstance(result.output, DeferredToolRequests):
            await self._settle(None, False)
        return result

    async def _settle(self, reason: str | None, stop: bool) -> None:
        await sync_to_async(self.charter.settle)(reason, stop)


def _spend(charter: AgentCharter) -> Iterator[AbstractCapability[Any]]:
    ceilings: list[tuple[str, Any, str, Decimal | None]] = [
        (_BUDGET, "run", charter.handle, charter.run_usd),
        (_BUDGET, "day", charter.handle, charter.day_usd),
    ]
    if charter.work is not None:
        ceilings.append((WORK_BUDGET, "total", charter.work.thread_id, charter.work.usd))
    if all(usd is None for *_, usd in ceilings):
        return
    if charter.store is None:
        raise ImproperlyConfigured(
            f"The named agent {charter.handle!r} has a spend limit, or work with a budget, and "
            "nowhere to count it. Return a store from spend_store() on its model."
        )
    _need_harness()
    from pydantic_ai_harness.spend_limits import Budget, SpendLimits  # noqa: PLC0415 - the [harness] extra

    yield SpendLimits(
        budgets=[
            Budget(name=name, usd=usd, window=window, scope=partial(_scope, scope))
            for name, window, scope, usd in ceilings
            if usd is not None
        ],
        store=charter.store,
        id="named_agent_spend",
    )


def _scope(key: str, _: RunContext[Any]) -> str:
    return key


def _loops(agent: Any) -> AbstractCapability[Any]:
    """The mount's thresholds, whichever of the run's guards came first."""
    _need_harness()
    configs: list[LoopDetectionConfig] = []

    def collect(capability: AbstractCapability[Any]) -> None:
        if isinstance(capability, CharterGuard) and capability.loop_detection is not None:
            configs.append(capability.loop_detection)

    agent.root_capability.apply(collect)
    loops = build_detect_loops(replace((configs or [LoopDetectionConfig()])[0], action="error"))
    loops.id = "named_agent_loops"
    return loops


def _need_harness() -> None:
    if find_spec("pydantic_ai_harness") is None:
        raise ImproperlyConfigured(
            "A named agent's own work, and a limit on what it spends, need the [harness] extra: "
            "install django-spec-agents[harness]."
        )


def _is_spend(error: Exception) -> bool:
    from pydantic_ai_harness.spend_limits import SpendLimitExceeded  # noqa: PLC0415 - the [harness] extra

    return isinstance(error, SpendLimitExceeded)


def _reason_for(error: Exception, stop: bool) -> str:
    """What a limit or a loop says; any other error's text may hold data or a secret."""
    worded = stop or isinstance(error, UsageLimitExceeded)
    return str(error) if worded else type(error).__name__


def _stops(error: Exception) -> bool:
    from pydantic_ai_harness.detect_loops import LoopDetectedError  # noqa: PLC0415 - the [harness] extra

    own = f"Budget {_BUDGET!r} "
    return isinstance(error, LoopDetectedError) or (_is_spend(error) and own in str(error))


__all__ = ["CharterGuard"]
