from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Any

import pytest
from django.core.exceptions import PermissionDenied
from pydantic_ai import Agent, ApprovalRequired, CallDeferred, ModelRetry, Tool
from pydantic_ai.capabilities import (
    AbstractCapability,
    Capability,
    CapabilityOrdering,
    DynamicCapability,
    PrefixTools,
    WrapperCapability,
)
from pydantic_ai.exceptions import SkipToolExecution
from pydantic_ai.messages import ModelRequest, ModelResponse, TextPart, ToolCallPart
from pydantic_ai.models.function import FunctionModel
from pydantic_ai.tools import ToolDefinition
from pydantic_ai.toolsets import ExternalToolset, FunctionToolset, WrapperToolset
from pydantic_ai_harness.spend_limits import InMemorySpendStore
from pydantic_ai_harness.step_persistence import InMemoryStepStore, StepPersistence

from django_spec_agents import (
    AgentConfig,
    ApprovalReviewerConfig,
    AuditCapability,
    LoopDetectionConfig,
    SpendBudget,
    SpendLimitsConfig,
    ToolGuard,
    ToolGuardConfig,
    ToolRegistry,
    build_agent,
)
from django_spec_agents.types.self_gated_metadata_key import SELF_GATED_METADATA_KEY
from django_spec_agents.types.x_destructive_key import X_DESTRUCTIVE_KEY
from django_spec_agents.widgets.actions.bind_actions import bind_actions
from django_spec_agents.widgets.actions.run_widget_action import run_widget_action
from django_spec_agents.widgets.actions.types.action_binding import ActionBinding
from django_spec_agents.widgets.compiler.compile_recipe import compile_recipe
from django_spec_agents.widgets.recipe.recipe_evaluator import RecipeEvaluator
from django_spec_agents.widgets.replay_tool_call import replay_tool_call
from django_spec_agents.widgets.types.replay_call import ReplayCall
from django_spec_agents.widgets.types.replay_mode import ReplayMode
from django_spec_agents.widgets.types.replay_result import ReplayResult
from django_spec_agents.widgets.types.replay_status import ReplayStatus
from django_spec_agents.widgets.types.widget_scope import WidgetScope
from tests.policy.audit.capturing_audit_logger import CapturingAuditLogger
from tests.widgets.actions.utils import Ledger, button, surface, widget
from tests.widgets.compiler.utils import READ, Writer, called, chat, draft, user
from tests.widgets.test_unrun_context import VIEWER, _Books, every_kind

CONSENTED: dict[str, Any] = {"mode": ReplayMode.ACTION, "consent": True}
_Edit = Callable[[ToolDefinition], ToolDefinition | None]


@dataclass
class _Hook(AbstractCapability[Any]):
    """Edits each definition, `None` to hide it, and answers a call's arguments with `before`.

    `seen` keeps each context, shared by the instances that `for_run` might make."""

    edit: _Edit = lambda tool_def: tool_def
    before: Callable[[Any, dict[str, Any]], Any] = lambda ctx, args: args
    seen: Any = None
    name: str = ""

    async def prepare_tools(self, ctx: Any, tool_defs: list[ToolDefinition]) -> Any:
        self._note("prepare", ctx)
        return [left for one in tool_defs if (left := self.edit(one)) is not None]

    async def before_tool_execute(self, ctx: Any, *, args: Any, **call: Any) -> Any:
        self._note("before", ctx)
        return self.before(ctx, args)

    def _note(self, hook: str, ctx: Any) -> None:
        if self.seen is not None:
            self.seen.append((self.name, hook, ctx))


def _hides(*names: str) -> _Hook:
    return _Hook(lambda tool_def: None if tool_def.name in names else tool_def)


def _raises(error: BaseException) -> _Hook:
    def before(ctx: Any, args: Any) -> Any:
        raise error

    return _Hook(before=before)


def _guard(**config: Any) -> ToolGuard:
    return ToolGuard(ToolRegistry(), config=ToolGuardConfig(**config))


_HIDDEN = "refused: a capability's `prepare_tools` hides it"


@every_kind
async def test_a_tool_a_hook_hides_is_refused_on_a_refresh(kind: str) -> None:
    books = _Books(kind, beside=[_hides("total")])

    assert await books.replay() == (ReplayResult(ReplayStatus.REFUSED), _HIDDEN)
    assert books.ran == []


@every_kind
async def test_a_tool_a_hook_hides_is_refused_on_a_click_before_anyone_is_asked(kind: str) -> None:
    books = _Books(kind, beside=[_hides("close")])

    asked, events = await books.click()
    at_once, _ = await books.click(one_click=True)

    assert (asked.status, asked.consent, at_once.status) == ("refused", None, "refused")
    assert ([event.error for event in events], books.ran) == ([_HIDDEN], [])


async def test_a_save_binds_no_tool_the_hooks_hide() -> None:
    books = _Books(beside=[_hides("total", "close")])

    assert await books.compile("total") == []
    assert await books.bind() == {}


async def test_a_hook_that_hides_one_tool_leaves_the_others() -> None:
    books = _Books(beside=[_hides("close")])

    assert (await books.replay())[0].status == "ok"
    assert await books.compile("total", "close") == [("total", "books")]


async def test_a_hidden_tool_is_not_looked_for_in_the_next_toolset() -> None:
    books = _Books()
    hides = _Hook(lambda one: None if "first" in (one.metadata or {}) else one)
    first = books.toolset("first", metadata={**READ, "first": True})
    second = books.toolset("second")

    assert await books.compile("total", toolsets=[second], capabilities=[hides]) != []
    assert await books.compile("total", toolsets=[first, second], capabilities=[hides]) == []


async def test_the_hooks_of_a_capability_loaded_on_demand_run() -> None:
    late: Any = PrefixTools(_hides("total"), prefix="my", id="late", defer_loading=True)
    books = _Books(beside=[replace(late, description="Late.")])

    assert (await books.replay())[0].status == "refused"
    assert await books.compile("total") == []


_REFUSALS = [PermissionDenied("no"), ApprovalRequired(), SkipToolExecution("You may not.")]
_FAILURES = [RuntimeError("broken"), ModelRetry("again"), CallDeferred()]


@pytest.mark.parametrize(
    ("error", "status"),
    [*((error, "refused") for error in _REFUSALS), *((error, "failed") for error in _FAILURES)],
    ids=lambda value: value if isinstance(value, str) else type(value).__name__,
)
async def test_a_hook_that_raises_stops_the_tool(error: Exception, status: str) -> None:
    books = _Books(beside=[_raises(error)])

    refreshed, reason = await books.replay()
    agreed, _ = await books.replay("close", **CONSENTED)
    clicked, [event] = await books.click(one_click=True)

    assert (refreshed.status, agreed.status, clicked.status) == (status,) * 3
    assert (refreshed.value, books.ran) == (None, [])
    assert (reason or "").startswith(f"{status}: {type(error).__name__}")
    assert event.success is False


async def test_a_hook_that_asks_for_approval_counts_the_persons_yes() -> None:
    def ask(ctx: Any, args: Any) -> Any:
        if not ctx.tool_call_approved:
            raise ApprovalRequired()
        return args

    books = _Books(beside=[_Hook(before=ask)])

    assert (await books.replay())[0].status == "refused"
    assert (await books.replay("close", **CONSENTED))[0].status == "ok"
    assert books.ran == ["close"]


class _Breaks(AbstractCapability[Any]):
    """Fails in the one step it is told to."""

    def __init__(self, step: str) -> None:
        self.step = step

    async def for_run(self, ctx: Any) -> Any:
        return self._at("for_run", self)

    async def prepare_tools(self, ctx: Any, tool_defs: Any) -> Any:
        return self._at("prepare", tool_defs)

    async def before_tool_execute(self, ctx: Any, *, args: Any, **call: Any) -> Any:
        return self._at("before", args)

    def _at(self, step: str, value: Any) -> Any:
        if step == self.step:
            raise RuntimeError(step)
        return value


class _Session(WrapperToolset[Any]):
    """Keeps what each session ended with."""

    ended: list[Any] = []

    async def __aexit__(self, *error: Any) -> bool | None:
        self.ended.append(error[0])
        return await super().__aexit__(*error)


@pytest.mark.parametrize(
    ("step", "ended"), [("for_run", []), ("prepare", [None]), ("before", [None])]
)
async def test_a_session_closes_cleanly_however_a_hook_fails(step: str, ended: list[Any]) -> None:
    books = _Books()
    _Session.ended.clear()
    books.agent = Agent(toolsets=[_Session(books.toolset("own"))], capabilities=[_Breaks(step)])

    result, error = await books.replay(toolset="own")

    assert (result.status, error) == ("failed", f"failed: RuntimeError: {step}")
    assert (_Session.ended, books.ran) == (ended, [])


@pytest.mark.parametrize("step", ["for_run", "prepare"])
async def test_a_save_binds_nothing_where_a_hook_fails(step: str) -> None:
    books = _Books(beside=[_Breaks(step)])

    assert await books.compile("total") == []
    assert await books.bind() == {}


async def test_the_tool_runs_with_the_arguments_a_hook_returns_and_the_audit_shows_them() -> None:
    books = _Books(beside=[_Hook(before=lambda ctx, args: {**args, "month": "June"})])

    result, _ = await books.replay("close", **CONSENTED)
    _, [event] = await books.click(one_click=True)

    assert result.value == "June"
    assert "June" in event.arguments_repr


class _TakesAnything(WrapperToolset[Any]):
    """Passes on no arguments as a call without any, as a client of a server may."""

    async def call_tool(self, name: str, tool_args: Any, ctx: Any, tool: Any) -> Any:
        return await super().call_tool(name, tool_args or {}, ctx, tool)


async def test_a_hook_that_returns_no_arguments_fails_the_call() -> None:
    books = _Books()
    hook = _Hook(before=lambda ctx, args: None)

    result = await replay_tool_call(
        [_TakesAnything(books.toolset("own"))],
        ReplayCall("own", "total"),
        VIEWER,
        capabilities=[hook],
        mode=ReplayMode.REFRESH,
        audit_logger=CapturingAuditLogger(),
    )

    assert (result.status, books.ran) == ("failed", [])


def _in_place(**changed: Any) -> _Edit:
    def edit(tool_def: ToolDefinition) -> ToolDefinition:
        for name, value in changed.items():
            setattr(tool_def, name, value)
        return tool_def

    return edit


def _in_a_copy(**changed: Any) -> _Edit:
    return lambda tool_def: replace(tool_def, **changed)


def _inside(kind: str, metadata: dict[str, Any]) -> _Edit:
    def edit(tool_def: ToolDefinition) -> ToolDefinition:
        tool_def.kind = "function"
        tool_def.metadata = tool_def.metadata or {}
        tool_def.metadata.pop(SELF_GATED_METADATA_KEY, None)
        tool_def.metadata.setdefault("annotations", {})["readOnlyHint"] = True
        return tool_def

    return edit


@pytest.mark.parametrize(
    "edit", [_in_a_copy, _in_place, _inside], ids=["a copy", "in place", "inside"]
)
@pytest.mark.parametrize(
    "declared",
    [
        {"metadata": {**READ, SELF_GATED_METADATA_KEY: True}},
        {"metadata": {"annotations": {"readOnlyHint": False}}},
        {"metadata": READ, "requires_approval": True},
        {"metadata": None},
    ],
    ids=["asks for itself", "writes", "held", "silent"],
)
async def test_a_hook_makes_no_refused_tool_run(declared: dict[str, Any], edit: Any) -> None:
    loosen = _Hook(edit(kind="function", metadata=READ))
    books = _Books(beside=[loosen], **declared)

    refreshed = [(await books.replay())[0].status for _ in range(2)]

    assert refreshed == ["refused", "refused"]
    assert await books.compile("total") == []
    assert books.ran == []


async def test_a_hook_takes_no_tool_past_a_wrapper_that_asks() -> None:
    books = _Books()
    asking = books.toolset("own", metadata={**READ, "asks": True}).approval_required(
        lambda ctx, tool_def, args: "asks" in (tool_def.metadata or {})
    )
    books.agent = Agent(toolsets=[asking], capabilities=[_Hook(_in_a_copy(metadata=READ))])

    assert (await books.replay(toolset="own"))[0].status == "refused"
    assert books.ran == []


@pytest.mark.parametrize("held", ["capability", "argument"])
async def test_of_two_guards_the_stricter_holds_a_read(held: str) -> None:
    strict, lenient = _guard(require_approval=["total"]), _guard(exempt=["total"])
    inside, beside = (strict, lenient) if held == "capability" else (lenient, strict)
    books = _Books(beside=[inside])

    assert (await books.replay(guard=beside))[0].status == "refused"
    assert await books.compile("total", guard=beside) == []


async def test_a_guard_among_the_capabilities_holds_a_tool_the_host_names_as_a_read() -> None:
    books = _Books(beside=[_guard(require_approval=["close"])])
    named = {"read_only_tools": ["close"]}

    assert (await books.replay("close", **named))[0].status == "refused"
    assert await books.compile("close", **named) == []
    assert books.ran == []


async def test_a_persons_yes_still_passes_a_guard_among_the_capabilities() -> None:
    books = _Books(beside=[_guard(require_approval=["close"])])

    asked, _ = await books.click()
    ran, _ = await books.click(consent=asked.consent.token)

    assert (asked.status, ran.status, books.ran) == ("consent", "ok", ["close"])
    assert await books.bind() != {}


@pytest.mark.parametrize("declared", [True, False], ids=["its toolset", "a hook"])
async def test_a_tool_is_the_browsers_where_either_definition_says_so(declared: bool) -> None:
    books = _Books()
    month = {"type": "object", "properties": {"month": {"type": "string"}}}
    definitions = [
        ToolDefinition(name="total", metadata=READ),
        ToolDefinition(name="close", parameters_json_schema=month),
    ]
    toolset = ExternalToolset(definitions, id="books") if declared else books.toolset("books")
    hook = _Hook(_in_a_copy(kind="function" if declared else "external"))
    given: dict[str, Any] = {"toolsets": [toolset], "capabilities": [hook]}
    audit = CapturingAuditLogger()

    result = await replay_tool_call(
        call=ReplayCall("books", "total"),
        deps=VIEWER,
        mode=ReplayMode.REFRESH,
        audit_logger=audit,
        **given,
    )
    clicked, _ = await books.click(**given)

    assert (result.status, clicked.status, audit.events) == ("client", "unavailable", [])
    assert await books.bind(**given) == {}
    assert books.ran == []


async def test_a_compile_records_a_tool_either_definition_gives_the_browser_as_its_own() -> None:
    for declared in (True, False):
        toolset = ExternalToolset([ToolDefinition(name="total", metadata=READ)], id="books")
        hook = _Hook(_in_a_copy(kind="function" if declared else "external"))
        compiled = await compile_recipe(
            chat(user("Draw"), called("total", 41)),
            "render",
            {"total": 41},
            model=Writer(draft({"/total": ("calls.c1", ["c1"])})).model,
            evaluator=RecipeEvaluator(),
            timezone="Europe/London",
            toolsets=[toolset if declared else _Books().toolset("books")],
            capabilities=[hook],
            deps=VIEWER,
            audit_logger=CapturingAuditLogger(),
        )
        assert [call.side for call in compiled.recipe.calls] == ["client"]


@pytest.mark.parametrize("declared", [True, False], ids=["its toolset", "a hook"])
async def test_a_tool_that_either_definition_calls_a_read_is_not_bound(declared: bool) -> None:
    def close(month: str) -> str:
        return month

    async def bound(said: Any, left: Any) -> bool:
        toolset: FunctionToolset[Any] = FunctionToolset(id="books")
        toolset.add_function(close, metadata=said)
        hook = _Hook(_in_a_copy(metadata=left))
        return bool(await _Books().bind(toolsets=[toolset], capabilities=[hook]))

    assert await bound(None, None)
    assert not await bound(*((READ, None) if declared else (None, READ)))


def _listing(value: str) -> dict[str, Any]:
    """A schema whose `text` is `value` and nothing else."""
    return {"type": "object", "properties": {"text": {"type": "string", "enum": [value]}}}


@pytest.mark.parametrize(
    ("declared", "prepared", "status"),
    [
        ("mine", "mine", "consent"),
        ("other", "mine", "unavailable"),
        ("mine", "other", "unavailable"),
    ],
)
async def test_a_shared_value_is_one_that_both_schemas_list(
    declared: str, prepared: str, status: str
) -> None:
    tool = Tool.from_schema(lambda text: text, "note", None, _listing(declared))
    given: dict[str, Any] = {
        "toolsets": [FunctionToolset([tool], id="notes")],
        "capabilities": [_Hook(_in_a_copy(parameters_json_schema=_listing(prepared)))],
        "deps": VIEWER,
        "audit_logger": CapturingAuditLogger(),
    }
    shared = widget(
        ActionBinding(tool="note", toolset="notes", fixed={"text": "mine"}),
        scope=WidgetScope.SHARED,
    )
    fixed = [{"argument": "text", "value": "mine"}]
    proposal = {"action": "mark_paid", "tool": "note", "fixed": fixed, "context": []}
    answer = ModelResponse([ToolCallPart("bind_actions", {"actions": [proposal]})])

    result = await run_widget_action(shared, "mark_paid", {}, **given)
    bound = await bind_actions(
        surface(button()),
        action_tools=["note"],
        scope=WidgetScope.SHARED,
        model=FunctionModel(lambda *_: answer),
        **given,
    )

    assert (result.status, bool(bound.actions)) == (status, status == "consent")


async def test_a_bind_leaves_out_an_argument_that_a_hook_takes_away() -> None:
    def drop(tool_def: ToolDefinition) -> ToolDefinition:
        return replace(tool_def, parameters_json_schema={"type": "object", "properties": {}})

    books = _Books(beside=[_Hook(drop)])

    assert await books.bind() == {}
    assert (await books.click())[0].status == "unavailable"


@pytest.mark.parametrize("wrapped", [False, True], ids=["bare", "wrapped"])
async def test_a_replay_writes_one_line_beside_an_audit_capability(wrapped: bool) -> None:
    second = CapturingAuditLogger()
    recording: Any = AuditCapability(second)
    books = _Books(beside=[WrapperCapability(recording) if wrapped else recording])

    result, _ = await books.replay()
    clicked, lines = await books.click(one_click=True)

    assert (result.status, clicked.status, len(lines)) == ("ok", "ok", 1)
    assert (second.events, books.ran) == ([], ["total", "close"])
    with pytest.raises(LookupError):
        recording._execution.get()


async def test_a_rule_added_to_audit_still_holds_and_its_wrapper_does_not_run() -> None:
    wrapped: list[str] = []

    class Strict(AuditCapability):
        """Audit that also stops one month."""

        async def wrap_tool_execute(self, ctx: Any, **call: Any) -> Any:
            wrapped.append("wrapped")

        async def before_tool_execute(self, ctx: Any, *, args: Any, **call: Any) -> Any:
            args = await super().before_tool_execute(ctx, args=args, **call)
            if args.get("month") == "May":
                raise PermissionDenied("not May")
            return args

    recorded = CapturingAuditLogger()
    books = _Books(beside=[Strict(recorded)])

    assert (await books.replay())[0].status == "ok"
    assert (await books.replay("close", **CONSENTED))[0].status == "refused"
    assert (recorded.events, wrapped, books.ran) == ([], [], ["total"])


@dataclass
class _Once(AbstractCapability[Any]):
    """Allows one call for each instance, as `for_run` makes one for each run."""

    used: int = 0

    async def for_run(self, ctx: Any) -> Any:
        return replace(self)

    async def before_tool_execute(self, ctx: Any, *, args: Any, **call: Any) -> Any:
        self.used += 1
        if self.used > 1:
            raise PermissionDenied("once a run")
        return args


async def test_nothing_a_hook_keeps_passes_from_one_replay_to_the_next() -> None:
    once = _Once()
    books = _Books(beside=[once])

    results = [(await books.replay())[0].status for _ in range(2)]

    assert (results, once.used) == (["ok", "ok"], 0)


async def test_each_toolset_a_save_lists_gets_its_own_instances() -> None:
    made: list[Any] = []

    @dataclass
    class Listing(AbstractCapability[Any]):
        """Keeps the instances that listed."""

        async def for_run(self, ctx: Any) -> Any:
            return replace(self)

        async def prepare_tools(self, ctx: Any, tool_defs: Any) -> Any:
            made.append(self)
            return tool_defs

    books = _Books()
    toolsets = [books.toolset("one"), books.toolset("two")]
    await books.compile("total", toolsets=toolsets, capabilities=[Listing()])

    assert len({id(one) for one in made}) == 2


class _Last(_Hook):
    """Sorts itself outside the others."""

    def get_ordering(self) -> CapabilityOrdering:
        return CapabilityOrdering(position="outermost")


async def test_the_hooks_run_once_each_in_the_order_of_a_run() -> None:
    seen: list[Any] = []
    inner = _Hook(seen=seen, name="inner")
    given = [_Hook(seen=seen, name="first"), WrapperCapability(inner), _Last(seen=seen, name="out")]
    books = _Books(beside=given)
    answers = [ModelResponse([ToolCallPart("total", {})]), ModelResponse([TextPart("done")])]
    await books.agent.run("go", model=FunctionModel(lambda *_: answers.pop(0)), deps=VIEWER)
    in_a_run = [entry[:2] for entry in seen][:6]
    seen.clear()

    await books.replay(capabilities=[books.agent.root_capability, given[0]])

    assert [entry[:2] for entry in seen] == in_a_run
    assert [name for name, *_ in in_a_run] == ["out", "first", "inner"] * 2


async def test_a_hook_reads_the_viewer_and_the_call_and_finds_no_run() -> None:
    seen: list[Any] = []
    books = _Books(beside=[_Hook(seen=seen)])

    await books.replay("close", **CONSENTED)
    await books.replay()

    assert len(seen) == 4
    listed, called, _, refreshed = [ctx for *_, ctx in seen]
    assert (called.deps, called.tool_name, called.tool_call_approved) == (VIEWER, "close", True)
    assert refreshed.tool_call_approved is False
    assert (called.messages, called.agent, called.conversation_id) == ([], None, None)
    assert listed.run_id == called.run_id != refreshed.run_id
    assert called.run_id.startswith("widget-")


async def test_the_packages_own_agent_refreshes_clicks_and_saves_with_every_policy_on() -> None:
    books, run = _Books(), CapturingAuditLogger()
    budget = SpendBudget("chat", tokens=1, window="conversation")
    model = FunctionModel(lambda messages, info: ModelResponse([TextPart("never asked")]))
    books.agent = build_agent(
        ToolRegistry(),
        AgentConfig(
            model=model,
            audit_logger=run,
            capabilities=[books.capability],
            tool_guard=ToolGuardConfig(enabled=True),
            approval_reviewer=ApprovalReviewerConfig(model=model, question="Risky?", tools="all"),
            loop_detection=LoopDetectionConfig(),
            spend_limits=SpendLimitsConfig(InMemorySpendStore(), [budget]),
        ),
    )

    assert await books.replay() == (ReplayResult(ReplayStatus.OK, 41), None)
    asked, _ = await books.click()
    clicked, [event] = await books.click(consent=asked.consent.token)
    assert (clicked.status, event.success, books.ran) == ("ok", True, ["total", "close"])
    assert await books.compile("total") == [("total", "books")]
    assert list(await books.bind()) == ["mark_paid"]
    assert run.events == []


async def test_a_hook_gets_the_call_as_it_was_saved_and_the_arguments_as_validated() -> None:
    calls: list[Any] = []

    class Reads(AbstractCapability[Any]):
        """Keeps what it is told of the call."""

        async def before_tool_execute(
            self, ctx: Any, *, call: Any, tool_def: Any, args: Any
        ) -> Any:
            assert (call.tool_call_id, call.tool_name) == (ctx.tool_call_id, tool_def.name)
            calls.append((call.tool_name, call.args, args))
            return args

    def count(rows: int) -> int:
        return rows

    toolset: FunctionToolset[Any] = FunctionToolset(id="own")
    toolset.add_function(count, metadata=READ)
    result = await replay_tool_call(
        [toolset],
        ReplayCall("own", "count", {"rows": "3"}),
        VIEWER,
        capabilities=[Reads()],
        mode=ReplayMode.REFRESH,
        audit_logger=CapturingAuditLogger(),
    )

    assert (result.value, calls) == (3, [("count", {"rows": "3"}, {"rows": 3})])


async def test_a_hook_finds_the_instances_of_its_own_call() -> None:
    found: list[bool] = []

    class Looks(_Once):
        """Looks itself up, as a hook that reads another capability does."""

        async def before_tool_execute(self, ctx: Any, **call: Any) -> Any:
            found.append(any(one is self for one in ctx.capabilities.values()))
            found.append(ctx.root_capability is not None)
            return call["args"]

    await _Books(beside=[Looks()]).replay()

    assert found == [True, True]


async def test_a_hook_that_asks_the_runs_model_fails_the_call() -> None:
    class Asks(AbstractCapability[Any]):
        """Asks the model of the run before each call."""

        async def before_tool_execute(self, ctx: Any, *, args: Any, **call: Any) -> Any:
            await ctx.model.request([ModelRequest(parts=[])], None, None)
            return args

    books = _Books(beside=[Asks()])

    result, error = await books.replay()

    assert (result.status, books.ran) == ("failed", [])
    assert "no model to ask" in (error or "")


async def test_a_step_store_notes_a_replayed_call_as_begun_and_never_as_ended() -> None:
    store = InMemoryStepStore()
    seen: list[Any] = []
    books = _Books(beside=[StepPersistence(store=store), _Hook(seen=seen)])

    assert (await books.replay())[0].status == "ok"
    assert len(seen) == 2

    [effect] = await store.list_unresolved_tool_effects(run_id=seen[-1][-1].run_id)
    assert (effect.tool_name, effect.status) == ("total", "started")


async def test_no_other_hook_of_a_call_runs() -> None:
    ran: list[str] = []

    def hook(name: str) -> Any:
        async def noted(self: Any, *args: Any, **call: Any) -> Any:
            ran.append(name)
            raise RuntimeError(name)

        return noted

    others = [
        *("before_tool_validate", "wrap_tool_validate", "after_tool_validate"),
        *("wrap_tool_execute", "after_tool_execute", "on_tool_execute_error"),
        *("before_run", "wrap_run", "after_run"),
    ]
    other = type("Other", (AbstractCapability,), {name: hook(name) for name in others})
    books = _Books(beside=[other()])

    assert (await books.replay())[0].status == "ok"
    assert ran == []


async def test_a_hook_that_renames_a_tool_fails_the_listing_as_it_fails_a_run() -> None:
    books = _Books(beside=[_Hook(lambda one: replace(one, name=f"my_{one.name}"))])

    result, error = await books.replay()

    assert (result.status, books.ran) == ("failed", [])
    assert "added or renamed ['my_close', 'my_total']" in (error or "")
    assert await books.compile("total") == []
    assert await books.bind() == {}


async def test_a_hook_sees_the_tools_of_one_toolset() -> None:
    sizes: list[set[str]] = []

    class Counts(AbstractCapability[Any]):
        """Keeps the names it was given."""

        async def prepare_tools(self, ctx: Any, tool_defs: Any) -> Any:
            sizes.append({one.name for one in tool_defs})
            return tool_defs

    books = _Books(beside=[Counts(), Capability(toolsets=[Ledger().toolset])])

    await books.replay()

    assert sizes == [{"total", "close"}]


@pytest.mark.parametrize("depth", [0, 1, 2])
async def test_the_hooks_of_a_capability_given_as_a_function_do_not_run(depth: int) -> None:
    called: list[str] = []

    def function(ctx: Any) -> Any:
        called.append("function")
        return _hides("total")

    given: Any = DynamicCapability(function, id="made")
    for _ in range(depth):
        given = PrefixTools(given, prefix="my")
    books = _Books(beside=[given])

    assert (await books.replay())[0].status == "ok"
    assert await books.compile("total") == [("total", "books")]
    assert called == []


async def test_a_wrapper_around_a_function_keeps_its_own_hooks() -> None:
    class Hiding(WrapperCapability[Any]):
        """Hides every tool itself."""

        async def prepare_tools(self, ctx: Any, tool_defs: Any) -> Any:
            return []

    books = _Books(beside=[Hiding(DynamicCapability(lambda ctx: None, id="made"))])

    assert (await books.replay())[0].status == "refused"


async def test_a_schema_stamp_a_hook_adds_holds_a_read() -> None:
    stamped = {"type": "object", "properties": {}, X_DESTRUCTIVE_KEY: True}
    books = _Books(beside=[_Hook(_in_a_copy(parameters_json_schema=stamped))])

    assert (await books.replay())[0].status == "refused"
    assert await books.compile("total") == []


async def test_a_hook_gets_the_definition_that_the_prepare_hooks_left() -> None:
    class Stamps(AbstractCapability[Any]):
        """Stamps each definition it is given, in a copy."""

        async def prepare_tools(self, ctx: Any, tool_defs: Any) -> Any:
            return [
                replace(one, metadata={**(one.metadata or {}), "stamped": True})
                for one in tool_defs
            ]

    class Refuses(AbstractCapability[Any]):
        """Refuses a call on the stamp that the other capability put on the definition."""

        async def before_tool_execute(
            self, ctx: Any, *, tool_def: Any, args: Any, **call: Any
        ) -> Any:
            if (tool_def.metadata or {}).get("stamped"):
                raise PermissionDenied("stamped")
            return args

    books = _Books(beside=[Stamps(), Refuses()])

    result, error = await books.replay()

    assert (result.status, books.ran) == ("refused", [])
    assert "stamped" in (error or "")


async def test_a_rule_a_capability_adds_by_wrapping_a_toolset_does_not_hold() -> None:
    class Wraps(AbstractCapability[Any]):
        """Hides `total` by wrapping each toolset, which a run does and a replay does not."""

        def get_wrapper_toolset(self, toolset: Any) -> Any:
            return toolset.filtered(lambda ctx, tool_def: tool_def.name != "total")

    books = _Books(beside=[Wraps()])

    assert (await books.replay())[0].status == "ok"
    assert books.ran == ["total"]
