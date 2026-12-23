from __future__ import annotations

import asyncio
from collections.abc import Iterator
from dataclasses import KW_ONLY, dataclass, replace
from importlib.util import find_spec
from typing import Any

from asgiref.sync import sync_to_async
from django.core.exceptions import ImproperlyConfigured
from pydantic_ai.capabilities import AbstractCapability, CombinedCapability, WrapRunHandler
from pydantic_ai.models import ModelRequestContext
from pydantic_ai.run import AgentRunResult
from pydantic_ai.tools import RunContext, ToolDefinition

from django_spec_agents.policy.charter.types.agent_charter import AgentCharter
from django_spec_agents.utils import is_standing_duty

_BUDGET = "named_agent"


@dataclass
class CharterGuard(AbstractCapability[Any]):
    """Holds a named agent's run to its charter, which it reads from ``ctx.deps.charter``.

    In any run of a named agent it counts the spend against the agent's own ceilings and ends a
    run that loops. In a standing duty, a run for no person, it also offers only the tools the
    charter names, and a limit, a loop or too many failed runs in a row disable the agent. A
    standing duty whose deps carry no charter is refused with ``ImproperlyConfigured``.

    ``build_agent`` and ``child_lineage_for`` compose it. Add it to an ``Agent`` you build
    yourself; more than one on a run counts once. A run of no named agent is left alone.
    """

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
            return _Allowed(charter, id=self.id) if duty else self
        outermost = not charter.runs
        charter.runs.add(run_id)
        guards = [*_spend(charter), *_loops(duty)]
        if duty:
            guards.append(_Allowed(charter, id=self.id))
            if outermost:
                guards.append(_Settled(charter))
        return CombinedCapability(guards)


@dataclass
class _Allowed(AbstractCapability[Any]):
    """Offers only the tools the charter names, native ones by their kind."""

    charter: AgentCharter
    _: KW_ONLY
    id: str | None

    async def prepare_tools(
        self, ctx: RunContext[Any], tool_defs: list[ToolDefinition]
    ) -> list[ToolDefinition]:
        return [tool for tool in tool_defs if tool.name in self.charter.tools]

    async def before_model_request(
        self, ctx: RunContext[Any], request_context: ModelRequestContext
    ) -> ModelRequestContext:
        asked = request_context.model_request_parameters
        native = [tool for tool in asked.native_tools if tool.kind in self.charter.tools]
        request_context.model_request_parameters = replace(asked, native_tools=native)
        return request_context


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
            # People may have spent the day's money: a duty refused at once did not run away.
            if not stop or ctx.usage.requests:
                await self._settle(str(error) or type(error).__name__, stop)
            raise
        await self._settle(None, False)
        return result

    async def _settle(self, reason: str | None, stop: bool) -> None:
        await sync_to_async(self.charter.settle)(reason, stop)


def _spend(charter: AgentCharter) -> Iterator[AbstractCapability[Any]]:
    ceilings = {"run": charter.run_usd, "day": charter.day_usd}
    if all(usd is None for usd in ceilings.values()):
        return
    if charter.store is None:
        raise ImproperlyConfigured(
            f"The named agent {charter.handle!r} has a spend limit and nowhere to count it. "
            "Return a store from spend_store() on its model."
        )
    from pydantic_ai_harness.spend_limits import Budget, SpendLimits  # noqa: PLC0415 - the [harness] extra

    yield SpendLimits(
        budgets=[
            Budget(name=_BUDGET, usd=usd, window=window, scope=lambda _: charter.handle)  # ty: ignore[invalid-argument-type]
            for window, usd in ceilings.items()
            if usd is not None
        ],
        store=charter.store,
        id="named_agent_spend",
    )


def _loops(duty: bool) -> Iterator[AbstractCapability[Any]]:
    if not duty and find_spec("pydantic_ai_harness") is None:
        return
    from pydantic_ai_harness.detect_loops import DetectLoops  # noqa: PLC0415 - the [harness] extra

    yield DetectLoops(action="error", id="named_agent_loops")


def _is_spend(error: Exception) -> bool:
    from pydantic_ai_harness.spend_limits import SpendLimitExceeded  # noqa: PLC0415 - the [harness] extra

    return isinstance(error, SpendLimitExceeded)


def _stops(error: Exception) -> bool:
    from pydantic_ai_harness.detect_loops import LoopDetectedError  # noqa: PLC0415 - the [harness] extra

    own = f"Budget {_BUDGET!r} "
    return isinstance(error, LoopDetectedError) or (_is_spend(error) and own in str(error))


__all__ = ["CharterGuard"]
