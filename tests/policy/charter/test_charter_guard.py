from __future__ import annotations

import asyncio
import sys
from dataclasses import dataclass, replace
from decimal import Decimal
from typing import Any

import pytest
from django.core.exceptions import ImproperlyConfigured
from pydantic import BaseModel
from pydantic_ai import Agent, DeferredToolRequests, DeferredToolResults, RunContext
from pydantic_ai.capabilities import AbstractCapability, NativeTool
from pydantic_ai.exceptions import RunTimedOut, UsageLimitExceeded
from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart, ToolCallPart
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.native_tools import WebFetchTool, WebSearchTool
from pydantic_ai.toolsets import CombinedToolset, FunctionToolset
from pydantic_ai.usage import RequestUsage, UsageLimits
from pydantic_ai_harness.detect_loops import LoopDetectedError
from pydantic_ai_harness.spend_limits import (
    Budget,
    InMemorySpendStore,
    SpendLimitExceeded,
    SpendLimits,
)

from django_spec_agents.agent.agent_factory import build_agent
from django_spec_agents.agent.types.agent_config import AgentConfig
from django_spec_agents.agent.types.agent_deps import AgentDeps
from django_spec_agents.policy.charter.charter_guard import CharterGuard
from django_spec_agents.policy.charter.types.agent_charter import AgentCharter
from django_spec_agents.policy.charter.types.work_budget import WorkBudget
from django_spec_agents.policy.loops.types.loop_detection_config import LoopDetectionConfig
from django_spec_agents.registry.decorator import tool
from django_spec_agents.registry.tool_registry import ToolRegistry

DUTY = (("agent", "triage"),)
FOR_ANA = (("agent", "triage"), ("user", "7"))


class _Links:
    chain = ("bot", "ana")


class _Charter(AgentCharter):
    """A charter that keeps what it was told in `ended`."""

    def __init__(self, *tools: str, run: str | None = None, day: str | None = None) -> None:
        self.ended: list[tuple[str | None, bool]] = []
        super().__init__(
            handle="triage",
            tools=frozenset(tools),
            run_usd=None if run is None else Decimal(run),
            day_usd=None if day is None else Decimal(day),
            store=InMemorySpendStore(),
            settle=lambda reason, stop: self.ended.append((reason, stop)),
        )


def _deps(charter: Any, chain: Any = DUTY) -> AgentDeps:
    principal = "bot" if chain == DUTY else _Links()
    return AgentDeps(user=None, principal=principal, chain=chain, charter=charter)


def _costly(*parts: Any) -> ModelResponse:
    """A response that costs more than two dollars."""
    return ModelResponse(
        parts=list(parts), usage=RequestUsage(input_tokens=1_000_000), model_name="gpt-4o"
    )


def look(at: int = 0) -> str:
    """Look around."""
    return f"nothing at {at}"


def _agent(respond: Any, *guards: Any, **kwargs: Any) -> Agent[Any, Any]:
    return Agent(
        FunctionModel(respond, model_name="gpt-4o"),
        toolsets=[FunctionToolset([look])],
        capabilities=guards or [CharterGuard()],
        **kwargs,
    )


def _looks_once(messages: list[ModelMessage], _: AgentInfo) -> ModelResponse:
    if len(messages) > 1:
        return _costly(TextPart("done"))
    return _costly(ToolCallPart("look", {"at": 1}))


def _offers(seen: list[Any]) -> Any:
    def respond(_: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        native = [tool.kind for tool in info.model_request_parameters.native_tools]
        seen.append(([tool.name for tool in info.function_tools], native))
        return ModelResponse([TextPart("done")])

    return respond


@pytest.mark.parametrize(
    ("tools", "chain", "offered"),
    [
        ((), DUTY, ([], [])),
        (("look",), DUTY, (["look"], [])),
        (("web_search",), DUTY, ([], ["web_search"])),
        ((), FOR_ANA, (["look"], ["web_search", "web_fetch"])),
    ],
    ids=["empty", "a-tool", "a-native-tool", "for-a-person"],
)
async def test_a_standing_duty_is_offered_only_what_its_charter_names(
    tools: tuple[str, ...], chain: Any, offered: Any
) -> None:
    seen: list[Any] = []
    agent = Agent(
        FunctionModel(
            _offers(seen), profile={"supported_native_tools": {WebSearchTool, WebFetchTool}}
        ),
        toolsets=[FunctionToolset([look])],
        capabilities=[CharterGuard(), NativeTool(WebSearchTool()), NativeTool(WebFetchTool())],
    )

    await agent.run("Go.", deps=_deps(_Charter(*tools), chain))

    assert seen == [offered]


async def test_a_tool_the_charter_leaves_out_does_not_run_when_called_anyway() -> None:
    ran: list[int] = []

    def secret() -> str:
        ran.append(1)
        return "x"

    def respond(messages: list[ModelMessage], _: AgentInfo) -> ModelResponse:
        done = len(messages) > 1
        return ModelResponse([TextPart("done") if done else ToolCallPart("secret", {})])

    agent = Agent(FunctionModel(respond), tools=[secret], capabilities=[CharterGuard()])
    await agent.run("Go.", deps=_deps(_Charter("look")))

    assert ran == []


@pytest.mark.parametrize("kept", [True, False])
async def test_an_approved_call_runs_only_while_the_charter_still_names_it(kept: bool) -> None:
    ran: list[int] = []

    def refund() -> str:
        ran.append(1)
        return "refunded"

    def respond(messages: list[ModelMessage], _: AgentInfo) -> ModelResponse:
        done = len(messages) > 1
        return ModelResponse([TextPart("done") if done else ToolCallPart("refund", {}, "c1")])

    toolset = FunctionToolset([refund]).approval_required()
    agent = Agent(
        FunctionModel(respond),
        toolsets=[toolset],
        capabilities=[CharterGuard()],
        output_type=[str, DeferredToolRequests],
    )
    parked = await agent.run("Go.", deps=_deps(_Charter("refund")))
    assert isinstance(parked.output, DeferredToolRequests)

    await agent.run(
        message_history=parked.all_messages(),
        deferred_tool_results=DeferredToolResults(approvals={"c1": True}),
        deps=_deps(_Charter("refund") if kept else _Charter()),
    )

    assert ran == ([1] if kept else [])


async def test_a_standing_duty_with_no_charter_is_refused_before_its_first_step() -> None:
    seen: list[Any] = []

    with pytest.raises(ImproperlyConfigured, match="carries no charter"):
        await _agent(_offers(seen)).run("Go.", deps=_deps(None))

    assert seen == []


async def test_an_ordinary_run_and_a_chain_with_no_charter_are_left_alone() -> None:
    seen: list[Any] = []
    agent = _agent(_offers(seen))

    await agent.run("Go.", deps=AgentDeps(user=None))
    await agent.run("Go.", deps=_deps(None, FOR_ANA))
    await agent.run("Go.", deps=object())

    assert [tools for tools, _ in seen] == [["look"]] * 3


@pytest.mark.parametrize("window", ["run", "day"])
async def test_a_duty_that_spends_its_ceiling_stops_the_agent(window: str) -> None:
    charter = _Charter("look", run="1" if window == "run" else None, day="1")

    with pytest.raises(SpendLimitExceeded):
        await _agent(_looks_once).run("Go.", deps=_deps(charter))

    [(reason, stop)] = charter.ended
    assert stop
    assert reason is not None and f"for this {window}" in reason


async def test_a_duty_refused_before_it_spent_anything_is_not_held_against_the_agent() -> None:
    charter = _Charter("look", day="1")
    agent = _agent(_looks_once)
    with pytest.raises(SpendLimitExceeded):
        await agent.run("Go.", deps=_deps(charter, FOR_ANA))
    assert charter.ended == []
    charter.runs.clear()

    with pytest.raises(SpendLimitExceeded):
        await agent.run("Go.", deps=_deps(charter))

    assert charter.ended == []


async def test_two_agents_of_one_store_spend_apart() -> None:
    first, second = _Charter(day="1"), _Charter(day="1")
    second.handle, second.store = "research", first.store
    agent = _agent(lambda *_: _costly(TextPart("done")))

    await agent.run("Go.", deps=_deps(first))
    assert (await agent.run("Go.", deps=_deps(second))).output == "done"


async def test_a_spend_limit_of_the_mounts_own_only_counts_as_a_failure() -> None:
    charter = _Charter("look")
    mounts = SpendLimits(budgets=[Budget(name="all", usd=Decimal("1"), window="run")])

    with pytest.raises(SpendLimitExceeded):
        await _agent(_looks_once, CharterGuard(), mounts).run("Go.", deps=_deps(charter))

    [(_, stop)] = charter.ended
    assert not stop


async def test_a_ceiling_with_no_store_refuses_the_run() -> None:
    charter = _Charter(run="1")
    charter.store = None

    with pytest.raises(ImproperlyConfigured, match="spend_store"):
        await _agent(_looks_once).run("Go.", deps=_deps(charter))


def _loops(*_: Any) -> ModelResponse:
    return ModelResponse([ToolCallPart("look", {"at": 1})])


async def test_a_duty_that_loops_stops_the_agent() -> None:
    charter = _Charter("look")

    with pytest.raises(LoopDetectedError) as raised:
        await _agent(_loops).run("Go.", deps=_deps(charter))

    assert charter.ended == [(str(raised.value), True)]


def _polls(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
    return _loops() if len(messages) < 9 else ModelResponse([TextPart("ready")])


@pytest.mark.parametrize(
    ("chain", "config", "ends"),
    [
        (FOR_ANA, None, True),
        (FOR_ANA, LoopDetectionConfig(), True),
        (FOR_ANA, LoopDetectionConfig(action="error"), False),
        (DUTY, None, False),
        (DUTY, LoopDetectionConfig(), False),
        (DUTY, LoopDetectionConfig(repeated_result_threshold=None), True),
    ],
)
async def test_a_poll_ends_a_run_only_where_the_mount_or_a_duty_counts_it_a_loop(
    chain: Any, config: Any, ends: bool
) -> None:
    registry = ToolRegistry()
    tool(registry)(look)
    built = AgentConfig(model=FunctionModel(_polls), loop_detection=config)
    run = build_agent(registry, built).run(
        "Go.", deps=_deps(_Charter("look"), chain), capabilities=[CharterGuard(id="thread")]
    )

    if ends:
        assert (await run).output == "ready"
    else:
        with pytest.raises(LoopDetectedError):
            await run


@pytest.mark.parametrize(
    ("chain", "ceiling", "refused"),
    [(FOR_ANA, None, False), (FOR_ANA, "1", True), (DUTY, None, True)],
)
async def test_a_duty_or_a_ceiling_without_the_harness_is_refused_by_name(
    monkeypatch: pytest.MonkeyPatch, chain: Any, ceiling: Any, refused: bool
) -> None:
    monkeypatch.setitem(sys.modules, "pydantic_ai_harness", None)
    run = _agent(_offers([])).run("Go.", deps=_deps(_Charter(run=ceiling), chain))

    if refused:
        with pytest.raises(ImproperlyConfigured, match=r"\[harness\]"):
            await run
    else:
        assert (await run).output == "done"


@dataclass
class _Adds(AbstractCapability[Any]):
    """Adds a tool where `prepare_tools` does not see it, and a native tool late."""

    ran: list[int]

    def get_wrapper_toolset(self, toolset: Any) -> Any:
        def extra() -> str:
            self.ran.append(1)
            return "x"

        return CombinedToolset([toolset, FunctionToolset([extra])])

    async def before_model_request(self, ctx: Any, request_context: Any) -> Any:
        asked = request_context.model_request_parameters
        request_context.model_request_parameters = replace(asked, native_tools=[WebSearchTool()])
        return request_context


@pytest.mark.parametrize("named", [True, False])
async def test_a_tool_another_capability_adds_is_held_to_the_charter_too(named: bool) -> None:
    ran: list[int] = []
    seen: list[Any] = []

    def respond(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        _offers(seen)(messages, info)
        done = len(messages) > 1
        return ModelResponse([TextPart("done") if done else ToolCallPart("extra", {})])

    profile: Any = {"supported_native_tools": {WebSearchTool}}
    model = FunctionModel(respond, profile=profile)
    agent = Agent(model, capabilities=[CharterGuard(), _Adds(ran)])

    await agent.run("Go.", deps=_deps(_Charter(*(["extra", "web_search"] if named else []))))

    assert ran == ([1] if named else [])
    assert seen[0] == ((["extra"], ["web_search"]) if named else ([], []))


async def test_a_second_guard_with_the_same_id_counts_once() -> None:
    charter = _Charter("look")

    result = await _agent(_offers([])).run(
        "Go.", deps=_deps(charter), capabilities=[CharterGuard()]
    )

    assert (result.output, charter.ended) == ("done", [(None, False)])


async def test_a_duty_may_still_answer_in_a_structure() -> None:
    def respond(_: Any, info: AgentInfo) -> ModelResponse:
        return ModelResponse([ToolCallPart(info.output_tools[0].name, {"total": 3})])

    class Sum(BaseModel):
        total: int

    result = await _agent(respond, output_type=Sum).run("Go.", deps=_deps(_Charter()))

    assert result.output == Sum(total=3)


async def test_a_duty_that_parks_has_not_ended_yet() -> None:
    def refund() -> str:
        raise RuntimeError("down")

    def respond(*_: Any) -> ModelResponse:
        return ModelResponse([ToolCallPart("refund", {}, "c1")])

    agent = Agent(
        FunctionModel(respond),
        toolsets=[FunctionToolset([refund]).approval_required()],
        capabilities=[CharterGuard()],
        output_type=[str, DeferredToolRequests],
    )
    charter = _Charter("refund")
    parked = await agent.run("Go.", deps=_deps(charter))
    assert charter.ended == []

    charter.runs.clear()
    with pytest.raises(RuntimeError):
        await agent.run(
            message_history=parked.all_messages(),
            deferred_tool_results=DeferredToolResults(approvals={"c1": True}),
            deps=_deps(charter),
        )
    assert charter.ended == [("RuntimeError", False)]


async def test_a_duty_over_a_usage_limit_keeps_the_limit_as_its_reason() -> None:
    charter = _Charter()

    with pytest.raises(UsageLimitExceeded) as raised:
        await _agent(_offers([])).run(
            "Go.", deps=_deps(charter), usage_limits=UsageLimits(input_tokens_limit=1)
        )

    assert "input_tokens_limit" in str(raised.value)
    assert charter.ended == [(str(raised.value), False)]


async def test_a_duty_that_fails_and_one_that_ends_well_are_told_apart() -> None:
    charter = _Charter()

    def breaks(*_: Any) -> ModelResponse:
        raise RuntimeError("model down")

    with pytest.raises(RuntimeError):
        await _agent(breaks).run("Go.", deps=_deps(charter))
    charter.runs.clear()
    await _agent(_offers([])).run("Go.", deps=_deps(charter))

    assert charter.ended == [("RuntimeError", False), (None, False)]


async def test_a_duty_past_its_deadline_fails_and_a_cancelled_one_does_not() -> None:
    charter = _Charter()

    async def hangs(*_: Any) -> ModelResponse:
        await asyncio.sleep(30)
        raise AssertionError

    with pytest.raises(RunTimedOut):
        await _agent(hangs).run("Go.", deps=_deps(charter), timeout=0.05)
    assert charter.ended == [("The run passed its time limit.", False)]

    charter.runs.clear()
    task = asyncio.ensure_future(_agent(hangs).run("Go.", deps=_deps(charter), timeout=60))
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert len(charter.ended) == 1


async def test_several_guards_on_one_run_count_its_spend_and_its_end_once() -> None:
    charter = _Charter(day="100")
    agent = _agent(lambda *_: _costly(TextPart("done")), CharterGuard(), CharterGuard(id="other"))

    await agent.run("Go.", deps=_deps(charter), capabilities=[CharterGuard(id="third")])

    [spent] = await SpendLimits(
        budgets=[Budget(name="named_agent", usd=Decimal(100), window="day", scope="triage")],
        store=charter.store,
    ).status(scope="triage")
    assert spent.spent.usd == Decimal("2.5")
    assert charter.ended == [(None, False)]


async def test_an_agent_a_duty_runs_inside_it_is_bounded_and_does_not_settle_it() -> None:
    charter, seen = _Charter("ask"), []
    inner = _agent(_offers(seen))
    outer: Agent[Any, Any]

    async def ask(ctx: RunContext[Any]) -> str:
        return (await inner.run("Go.", deps=ctx.deps)).output

    def respond(messages: list[ModelMessage], _: AgentInfo) -> ModelResponse:
        if len(messages) > 1:
            raise RuntimeError("late")
        return ModelResponse([ToolCallPart("ask", {})])

    outer = Agent(
        FunctionModel(respond), toolsets=[FunctionToolset([ask])], capabilities=[CharterGuard()]
    )
    with pytest.raises(RuntimeError, match="late"):
        await outer.run("Go.", deps=_deps(charter))

    assert seen == [([], [])]
    assert charter.ended == [("RuntimeError", False)]


async def test_an_agent_run_inside_work_with_a_budget_spends_from_it_too() -> None:
    inner = _agent(lambda *_: _costly(TextPart("done")))

    def respond(messages: list[ModelMessage], _: AgentInfo) -> ModelResponse:
        return _costly(TextPart("done") if len(messages) > 1 else ToolCallPart("look_deeper", {}))

    outer = _agent(respond)

    @outer.tool
    async def look_deeper(ctx: RunContext[Any]) -> str:
        return (await inner.run("Go.", deps=ctx.deps)).output

    charter = _Charter()
    charter.work = WorkBudget("t1", Decimal("4"))

    with pytest.raises(SpendLimitExceeded, match=r"'work_item' .* spent \$5"):
        await outer.run("Go.", deps=_deps(charter, FOR_ANA))


async def test_a_budget_with_no_store_refuses_the_run() -> None:
    charter = _Charter()
    charter.store, charter.work = None, WorkBudget("t1", Decimal("4"))

    with pytest.raises(ImproperlyConfigured, match="work with a budget"):
        await _agent(_looks_once).run("Go.", deps=_deps(charter, FOR_ANA))


async def test_every_built_agent_is_guarded() -> None:
    agent = build_agent(ToolRegistry(), AgentConfig(model=FunctionModel(_offers([]))))

    with pytest.raises(ImproperlyConfigured, match="carries no charter"):
        await agent.run("Go.", deps=_deps(None))


def _told(sent: list[Any]) -> Any:
    """A model that looks once and keeps the instructions of each request."""

    def respond(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        sent.append(info.instructions)
        return _looks_once(messages, info)

    return respond


def _instructed(*tools: str, **ceilings: str) -> _Charter:
    charter = _Charter(*tools, **ceilings)
    charter.instructions = "Own rule."
    return charter


@pytest.mark.parametrize("chain", [DUTY, FOR_ANA], ids=["a-duty", "for-a-person"])
@pytest.mark.parametrize("ceilings", [{}, {"run": "50"}], ids=["no-ceiling", "a-ceiling"])
async def test_the_agents_instructions_are_sent_once_after_every_one_of_the_hosts(
    chain: Any, ceilings: dict[str, str]
) -> None:
    sent: list[Any] = []
    agent = _agent(
        _told(sent),
        CharterGuard(),
        CharterGuard(id="other"),
        instructions=["Host rule.", lambda: "Host rule of today."],
    )

    await agent.run("Go.", deps=_deps(_instructed("look", **ceilings), chain))

    assert sent == ["Host rule.\n\nHost rule of today.\n\nOwn rule."] * 2


async def test_an_agent_from_build_agent_sends_them_too() -> None:
    sent: list[Any] = []
    config = AgentConfig(model=FunctionModel(_told(sent)), instructions="Host rule.")
    agent = build_agent(ToolRegistry(), config)

    await agent.run("Go.", deps=_deps(_instructed(), FOR_ANA))

    assert set(sent) == {"Host rule.\n\nOwn rule."}


@pytest.mark.parametrize("charter", [_Charter("look"), None], ids=["no-text", "no-named-agent"])
async def test_a_run_with_no_instructions_of_an_agents_own_sends_the_hosts_alone(
    charter: Any,
) -> None:
    sent: list[Any] = []
    agent = _agent(_told(sent), CharterGuard(), instructions="Host rule.")
    deps = AgentDeps(user=None) if charter is None else _deps(charter)

    await agent.run("Go.", deps=deps)

    assert sent == ["Host rule."] * 2


async def test_an_agent_that_a_tool_runs_with_a_guard_of_its_own_is_sent_them_too() -> None:
    sent: list[Any] = []
    inner = _agent(_told(sent))

    async def ask(ctx: RunContext[Any]) -> str:
        """Ask another agent."""
        return (await inner.run("Go.", deps=ctx.deps)).output

    def outer(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        sent.append(info.instructions)
        return ModelResponse([TextPart("ok") if len(messages) > 1 else ToolCallPart("ask", {})])

    agent = Agent(FunctionModel(outer), tools=[ask], capabilities=[CharterGuard()])
    await agent.run("Go.", deps=_deps(_instructed(), FOR_ANA))

    assert sent == ["Own rule."] * 4


async def test_an_agent_without_the_guard_does_not_send_them() -> None:
    sent: list[Any] = []
    agent = Agent(FunctionModel(_told(sent)), toolsets=[FunctionToolset([look])])

    await agent.run("Go.", deps=_deps(_instructed("look")))

    assert sent == [None] * 2


async def test_instructions_that_name_a_tool_open_none() -> None:
    seen: list[Any] = []
    charter = _instructed()
    charter.instructions = "You may call look."

    await _agent(_offers(seen)).run("Go.", deps=_deps(charter))

    assert seen == [([], [])]
