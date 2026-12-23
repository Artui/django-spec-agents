from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import pytest
from pydantic_ai import Agent, capabilities
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai_harness.guardrails import GuardrailResult, ToolGuardrail

from django_spec_agents.widgets.actions.types.action_status import ActionStatus
from django_spec_agents.widgets.types.replay_result import ReplayResult
from django_spec_agents.widgets.types.replay_status import ReplayStatus
from tests.widgets.test_unrun_context import _Books

_GUARDS: dict[str, dict[str, Any]] = {
    "guard": {"guard": lambda info: True},
    "uncalled_result_guard": {"result_guard": lambda info: True},
}
each_guard = pytest.mark.parametrize("guard", _GUARDS)


def _guarded(guard: str) -> _Books:
    return _Books(beside=[ToolGuardrail(**_GUARDS[guard])])


@each_guard
async def test_a_refresh_runs_with_a_capability_that_keeps_state(guard: str) -> None:
    assert await _guarded(guard).replay() == (ReplayResult(ReplayStatus.OK, 41), None)


@each_guard
async def test_an_action_runs_with_a_capability_that_keeps_state(guard: str) -> None:
    books = _guarded(guard)

    asked, _ = await books.click()
    result, [event] = await books.click(consent=asked.consent.token)

    assert (result.status, event.error, books.ran) == (ActionStatus.OK, None, ["close"])


@each_guard
async def test_a_save_keeps_the_calls_of_an_agent_with_a_capability_that_keeps_state(
    guard: str,
) -> None:
    assert await _guarded(guard).compile("total") == [("total", "books")]


async def test_a_guardrail_that_blocks_the_arguments_refuses_the_call() -> None:
    seen: list[Any] = []

    def guard(info: Any) -> GuardrailResult:
        seen.append((info.name, dict(info.args)))
        return GuardrailResult.block("no")

    books = _Books(beside=[ToolGuardrail(guard=guard)])

    refreshed, _ = await books.replay()
    asked, _ = await books.click()
    result, _ = await books.click(consent=asked.consent.token)

    assert (refreshed.status, result.status) == (ReplayStatus.REFUSED, ActionStatus.REFUSED)
    assert [name for name, _ in seen] == ["total", "close"]
    assert seen[-1] == ("close", {"month": "May"})
    assert books.ran == []


async def test_a_result_guard_is_never_called_and_the_value_comes_back() -> None:
    seen: list[Any] = []

    def result_guard(info: Any) -> GuardrailResult:
        seen.append(info.name)
        return GuardrailResult.block("no")

    books = _Books(beside=[ToolGuardrail(result_guard=result_guard)])

    assert await books.replay() == (ReplayResult(ReplayStatus.OK, 41), None)
    asked, _ = await books.click()
    result, _ = await books.click(consent=asked.consent.token)

    assert (result.status, books.ran, seen) == (ActionStatus.OK, ["total", "close"], [])


@pytest.fixture
def once() -> AbstractCapability[Any]:
    """A capability that offers tools the first time it is asked in a run, and never again."""
    if not hasattr(capabilities, "CapabilityState"):
        pytest.skip("pydantic-ai keeps a capability's state on the run from 2.83")

    @dataclass
    class Once(AbstractCapability[Any]):
        asked = capabilities.CapabilityState(list[int])

        async def prepare_tools(self, ctx: Any, tool_defs: Any) -> Any:
            asked = self.asked(ctx)
            asked.append(1)
            return tool_defs if len(asked) == 1 else []

    return Once()


async def test_each_call_starts_from_fresh_state(once: AbstractCapability[Any]) -> None:
    books = _Books(beside=[once])

    assert [(await books.replay())[0].status for _ in range(2)] == [ReplayStatus.OK] * 2


async def test_a_save_lists_each_toolset_from_fresh_state(once: AbstractCapability[Any]) -> None:
    books = _Books()
    other = books.toolset("other").renamed({"sum": "total"})
    books.agent = Agent(toolsets=[books.toolset("own"), other], capabilities=[once])

    assert await books.compile("total", "sum") == [("total", "own"), ("sum", "other")]
