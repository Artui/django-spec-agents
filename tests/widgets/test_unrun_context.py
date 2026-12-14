from __future__ import annotations

from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic_ai import Agent
from pydantic_ai.capabilities import AbstractCapability, Capability, DynamicCapability, PrefixTools
from pydantic_ai.messages import ModelResponse, ToolCallPart
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.tools import ToolDefinition
from pydantic_ai.toolsets import DynamicToolset, FunctionToolset

from django_spec_agents import AgentDeps, ToolGuard, ToolGuardConfig, ToolRegistry
from django_spec_agents.types.x_destructive_key import X_DESTRUCTIVE_KEY
from django_spec_agents.widgets.actions.bind_actions import bind_actions
from django_spec_agents.widgets.actions.run_widget_action import run_widget_action
from django_spec_agents.widgets.actions.types.action_binding import ActionBinding
from django_spec_agents.widgets.actions.types.action_status import ActionStatus
from django_spec_agents.widgets.compiler.compile_recipe import compile_recipe
from django_spec_agents.widgets.recipe.recipe_evaluator import RecipeEvaluator
from django_spec_agents.widgets.replay_tool_call import replay_tool_call
from django_spec_agents.widgets.types.replay_call import ReplayCall
from django_spec_agents.widgets.types.replay_mode import ReplayMode
from django_spec_agents.widgets.types.replay_result import ReplayResult
from django_spec_agents.widgets.types.replay_status import ReplayStatus
from django_spec_agents.widgets.types.widget_scope import WidgetScope
from django_spec_agents.widgets.unrun_context import unrun_context
from tests.policy.audit.capturing_audit_logger import CapturingAuditLogger
from tests.widgets.actions.utils import button, surface, widget
from tests.widgets.compiler.utils import READ, Writer, called, chat, draft, user

VIEWER = AgentDeps(user=SimpleNamespace(pk=1))
KINDS: dict[str, dict[str, Any]] = {
    "named": {"id": "books"},
    "unnamed": {},
    "deferred": {"id": "books", "defer_loading": True, "description": "The books."},
}
every_kind = pytest.mark.parametrize("kind", KINDS)


class _Books:
    """An agent whose capability brings a tool that reads and one that writes.

    `beside` are its other capabilities, and `ran` holds each tool and function that ran."""

    def __init__(self, kind: str = "named", beside: Any = (), **read: Any) -> None:
        self.ran: list[str] = []
        self.capability = Capability(toolsets=[self.toolset("books", **read)], **KINDS[kind])
        self.agent: Agent[Any, Any] = Agent(capabilities=[self.capability, *beside])

    def toolset(self, id: str, **read: Any) -> FunctionToolset[Any]:
        def total() -> int:
            self.ran.append("total")
            return 41

        def close(month: str) -> str:
            self.ran.append("close")
            return month

        toolset: FunctionToolset[Any] = FunctionToolset(id=id)
        toolset.add_function(total, **{"metadata": READ, **read})
        toolset.add_function(close)
        return toolset

    def function(self, ctx: Any) -> Any:
        self.ran.append("function")
        return Capability(toolsets=[self.toolset("made")])

    def own(self, ctx: Any) -> FunctionToolset[Any]:
        return self.toolset("inside")

    async def replay(
        self, name: str = "total", toolset: str | None = "books", **options: Any
    ) -> tuple[ReplayResult, str | None]:
        audit = CapturingAuditLogger()
        result = await replay_tool_call(
            self.agent.toolsets,
            ReplayCall(toolset, name, {"month": "May"} if name == "close" else {}),
            VIEWER,
            **{
                "capabilities": [self.agent.root_capability],
                "mode": ReplayMode.REFRESH,
                "audit_logger": audit,
                **options,
            },
        )
        [event] = audit.events
        return result, event.error

    async def click(self, toolset: str = "books", **options: Any) -> tuple[Any, list[Any]]:
        audit = CapturingAuditLogger()
        binding = ActionBinding(tool="close", toolset=toolset, context={"month": "/month"})
        result = await run_widget_action(
            widget(binding),
            "mark_paid",
            {"month": "May"},
            **{
                "toolsets": self.agent.toolsets,
                "capabilities": [self.agent.root_capability],
                "deps": VIEWER,
                "audit_logger": audit,
                **options,
            },
        )
        return result, audit.events

    async def compile(self, *tools: str, **options: Any) -> list[tuple[str, str | None]]:
        """The calls of the recipe, each of which a path of the data reads."""
        paths = {f"/{tool}": (f"calls.c{at}", [f"c{at}"]) for at, tool in enumerate(tools, 1)}
        compiled = await compile_recipe(
            chat(user("Draw"), *(called(tool, 41) for tool in tools)),
            "render",
            dict.fromkeys(tools, 41),
            **{
                "model": Writer(draft(paths)).model,
                "evaluator": RecipeEvaluator(),
                "timezone": "Europe/London",
                "toolsets": self.agent.toolsets,
                "capabilities": [self.agent.root_capability],
                "deps": VIEWER,
                "audit_logger": CapturingAuditLogger(),
                **options,
            },
        )
        return [(call.tool, call.toolset) for call in compiled.recipe.calls]

    async def bind(self, tool: str = "close", **options: Any) -> dict[str, ActionBinding]:
        proposal = {
            "action": "mark_paid",
            "tool": tool,
            "fixed": [],
            "context": [{"argument": "month", "key": "month"}],
        }

        def answer(messages: Any, info: AgentInfo) -> ModelResponse:
            return ModelResponse([ToolCallPart("bind_actions", {"actions": [proposal]})])

        bound = await bind_actions(
            surface(button(context={"month": "May"})),
            **{
                "action_tools": [tool],
                "scope": WidgetScope.PERSONAL,
                "model": FunctionModel(answer),
                "toolsets": self.agent.toolsets,
                "capabilities": [self.agent.root_capability],
                "deps": VIEWER,
                "audit_logger": CapturingAuditLogger(),
                **options,
            },
        )
        return dict(bound.actions)


class _HidesEveryTool(AbstractCapability[Any]):
    """Offers a run's model no tool."""

    async def prepare_tools(self, ctx: Any, tool_defs: list[ToolDefinition]) -> Any:
        return []


@every_kind
async def test_a_replay_reaches_a_tool_that_a_capability_brings(kind: str) -> None:
    books = _Books(kind)

    assert await books.replay() == (ReplayResult(ReplayStatus.OK, 41), None)
    assert books.ran == ["total"]


@every_kind
async def test_a_click_reaches_a_tool_that_a_capability_brings(kind: str) -> None:
    books = _Books(kind)

    asked, _ = await books.click()
    assert (asked.status, books.ran) == (ActionStatus.CONSENT, [])

    ran, [event] = await books.click(consent=asked.consent.token)
    assert (ran.status, event.success, books.ran) == (ActionStatus.OK, True, ["close"])


@every_kind
async def test_a_compile_and_a_bind_reach_a_tool_that_a_capability_brings(kind: str) -> None:
    books = _Books(kind)

    assert await books.compile("total") == [("total", "books")]
    assert await books.bind() == {
        "mark_paid": ActionBinding(tool="close", toolset="books", context={"month": "/month"})
    }
    assert books.ran == []


async def test_a_write_that_a_capability_brings_still_needs_a_persons_yes() -> None:
    books = _Books()

    refreshed, _ = await books.replay("close", consent=True)
    unasked, _ = await books.replay("close", mode=ReplayMode.ACTION)

    assert (refreshed.status, unasked.status, books.ran) == ("refused", "refused", [])


async def test_the_hosts_guard_holds_a_read_that_a_capability_brings() -> None:
    books = _Books(metadata={**READ, X_DESTRUCTIVE_KEY: False})
    guard = ToolGuard(ToolRegistry(), config=ToolGuardConfig(require_approval=["total"]))

    held, _ = await books.replay(guard=guard)

    assert (held.status, books.ran) == (ReplayStatus.REFUSED, [])
    assert await books.compile("total", guard=guard) == []


_Passed = Callable[[_Books], list[Any]]


@pytest.mark.parametrize(
    "passed",
    [
        lambda books: [books.agent.root_capability],
        lambda books: books.agent.root_capability.capabilities,
        lambda books: [books.agent.root_capability, books.capability],
        lambda books: iter([books.capability]),
    ],
    ids=["the root", "its parts", "one twice", "an iterator"],
)
async def test_the_root_and_its_parts_serve_alike(passed: _Passed) -> None:
    books = _Books("unnamed")

    assert (await books.replay(capabilities=passed(books)))[0].status == ReplayStatus.OK
    asked, _ = await books.click(capabilities=passed(books))
    ran, _ = await books.click(capabilities=passed(books), consent=asked.consent.token)
    assert (ran.status, books.ran) == (ActionStatus.OK, ["total", "close"])


def test_each_capability_is_known_once_and_under_a_text() -> None:
    named, unnamed = Capability(id="named"), Capability()

    ctx = unrun_context([], VIEWER, [named, unnamed, unnamed, named])

    assert list(ctx.capabilities.values()) == [named, unnamed]
    assert list(ctx.capabilities) == ["named", "<unrun:1>"]


async def test_two_capabilities_of_one_id_are_both_known() -> None:
    books, others = _Books(), _Books()
    toolset = others.toolset("others")
    other: Agent[Any, Any] = Agent(capabilities=[Capability(id="books", toolsets=[toolset])])
    both = {
        "toolsets": [*books.agent.toolsets, *other.toolsets],
        "capabilities": [books.agent.root_capability, other.root_capability],
    }

    assert await books.bind(**both)
    for name in ("books", "others"):
        asked, _ = await books.click(name, **both)
        assert asked.status == ActionStatus.CONSENT


async def test_a_wrapped_capability_and_the_one_inside_it_are_known() -> None:
    books = _Books()
    inner = Capability(id="inner", toolsets=[books.toolset("inner")])
    books.agent = Agent(capabilities=[PrefixTools(inner, prefix="my")])

    assert (await books.replay("my_total", "inner"))[0] == ReplayResult(ReplayStatus.OK, 41)


async def test_a_caller_that_names_no_capability_still_reaches_its_own_tools() -> None:
    books = _Books()
    books.agent = Agent(toolsets=[books.toolset("plain")])

    assert (await books.replay(toolset="plain", capabilities=()))[0].status == ReplayStatus.OK


_FROM_A_FUNCTION = "a capability given as a function brings 'made', and only a run calls it"
_PERHAPS = "; a capability given as a function, which only a run calls, may bring it"


@pytest.mark.parametrize("named", [True, False], ids=["given", "left out"])
@pytest.mark.parametrize("wrapped", [False, True], ids=["bare", "prefixed"])
async def test_a_capabilitys_function_never_runs(named: bool, wrapped: bool) -> None:
    books = _Books()
    made: Any = DynamicCapability(books.function, id="made")
    books.agent = Agent(capabilities=[PrefixTools(made, prefix="my") if wrapped else made])
    options = {} if named else {"capabilities": ()}

    result, error = await books.replay(toolset="made", **options)
    clicked, [event] = await books.click("made", **options)

    assert (result, clicked.status) == (ReplayResult(ReplayStatus.UNAVAILABLE), "unavailable")
    assert error == event.error == f"unavailable: {_FROM_A_FUNCTION}"
    assert await books.compile("total", **options) == []
    assert await books.bind(**options) == {}
    assert books.ran == []


async def test_a_function_passed_as_it_is_never_runs_and_is_named_as_the_reason() -> None:
    books = _Books()

    result, error = await books.replay(toolset="made", capabilities=[books.function])

    assert result == ReplayResult(ReplayStatus.UNAVAILABLE)
    assert error == f"unavailable: not one toolset 'made'{_PERHAPS}"
    assert books.ran == []


@pytest.mark.parametrize(
    ("toolset", "reason"), [("gone", _PERHAPS), ("twice", ""), (None, "")], ids=str
)
async def test_a_function_is_blamed_only_for_what_it_may_bring(
    toolset: str | None, reason: str
) -> None:
    books = _Books()
    twice = [books.toolset("twice"), books.toolset("twice")]
    books.agent = Agent(capabilities=[books.function], toolsets=twice)

    _, error = await books.replay(toolset=toolset)

    assert error == f"unavailable: not one toolset {toolset!r}{reason}"
    assert books.ran == []


async def test_a_call_saved_with_no_toolset_blames_no_function() -> None:
    books = _Books()
    books.agent = Agent(toolsets=[books.toolset("plain")])

    _, error = await books.replay(toolset=None, capabilities=[books.function])

    assert error == "unavailable: not one toolset None"


async def test_a_toolset_function_of_ones_own_is_no_capability_and_runs() -> None:
    books = _Books()
    own: DynamicToolset[Any] = DynamicToolset(books.own, id="own")
    books.agent = Agent(toolsets=[own])

    assert (await books.replay(toolset="own"))[0] == ReplayResult(ReplayStatus.OK, 41)


async def test_a_capability_left_out_fails_the_tools_of_the_others() -> None:
    books = _Books(beside=[Capability(toolsets=[FunctionToolset(id="other")])])

    result, error = await books.replay(capabilities=[books.capability])

    assert (result.status, books.ran) == (ReplayStatus.FAILED, [])
    assert "is not registered in this run" in (error or "")


async def test_a_capabilitys_hooks_do_not_run() -> None:
    books = _Books(beside=[_HidesEveryTool()])

    assert (await books.replay())[0].status == ReplayStatus.OK


async def test_a_toolset_that_is_gone_blames_no_function_where_there_is_none() -> None:
    _, error = await _Books().replay(toolset="gone")

    assert error == "unavailable: not one toolset 'gone'"


@pytest.mark.parametrize("parts", [False, True], ids=["the root", "what the agent was given"])
async def test_a_function_costs_the_other_capabilities_nothing(parts: bool) -> None:
    books = _Books("unnamed")
    given = [books.capability, books.function]
    books.agent = Agent(capabilities=given)
    options = {"capabilities": given} if parts else {}

    assert (await books.replay(**options))[0].status == ReplayStatus.OK
    assert (await books.click(**options))[0].status == ActionStatus.CONSENT
    assert await books.compile("total", **options) == [("total", "books")]
    assert await books.bind(**options)
    assert books.ran == ["total"]
