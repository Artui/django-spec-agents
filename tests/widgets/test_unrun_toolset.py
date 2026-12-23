from __future__ import annotations

import ast
import asyncio
import importlib
import importlib.util
from collections.abc import Callable
from copy import copy
from dataclasses import dataclass, field, replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pydantic_ai_harness
import pytest
from django.core.exceptions import PermissionDenied
from pydantic import TypeAdapter
from pydantic_ai import Agent, RunContext
from pydantic_ai.capabilities import (
    AbstractCapability,
    Capability,
    IncludeToolReturnSchemas,
    SetToolMetadata,
    ToolSearch,
    WrapperCapability,
)
from pydantic_ai.capabilities._deferred_capability_loader import DeferredCapabilityLoader
from pydantic_ai.durable_exec._base import BaseDurabilityCapability
from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart
from pydantic_ai.models.function import FunctionModel
from pydantic_ai.toolsets import FunctionToolset, WrapperToolset
from pydantic_ai_harness.background_tools import BackgroundTools
from pydantic_ai_harness.code_mode import CodeMode
from pydantic_ai_harness.code_mode._toolset import CodeModeToolset

from django_spec_agents import AgentDeps
from django_spec_agents.types.x_confirm_key import X_CONFIRM_KEY
from django_spec_agents.widgets.replay_tool_call import replay_tool_call
from django_spec_agents.widgets.types.replay_call import ReplayCall
from django_spec_agents.widgets.types.replay_mode import ReplayMode
from django_spec_agents.widgets.types.replay_result import ReplayResult
from django_spec_agents.widgets.types.replay_status import ReplayStatus
from django_spec_agents.widgets.types.widget_scope import WidgetScope
from django_spec_agents.widgets.unrun_hooks import _LEFT_OUT, _is_left_out
from django_spec_agents.widgets.unrun_toolset import _Innermost
from tests.policy.audit.capturing_audit_logger import CapturingAuditLogger
from tests.widgets.compiler.utils import READ
from tests.widgets.test_unrun_context import VIEWER, _Books, every_kind
from tests.widgets.test_unrun_hooks import CONSENTED, _Edit, _Hook, _in_a_copy, _Session

_HIDDEN = "refused: a capability's `get_wrapper_toolset` hides it"
WRITE = {"annotations": {"readOnlyHint": False}}


@dataclass
class _Wraps(AbstractCapability[Any]):
    """Wraps each toolset with `wrap`."""

    wrap: Callable[[Any], Any]

    def get_wrapper_toolset(self, toolset: Any) -> Any:
        return self.wrap(toolset)


def _without(*names: str) -> _Wraps:
    return _Wraps(lambda toolset: toolset.filtered(lambda ctx, tool: tool.name not in names))


def _edits(edit: _Edit) -> _Wraps:
    """A wrapper that edits each definition."""

    async def prepare(ctx: Any, tool_defs: Any) -> Any:
        return [edit(one) for one in tool_defs]

    return _Wraps(lambda toolset: toolset.prepared(prepare))


def _calls(around: Callable[..., Any]) -> _Wraps:
    """A wrapper whose `call_tool` is `around(inner, name, args, ctx, tool)`."""

    class Around(WrapperToolset[Any]):
        """Calls what it wraps through `around`."""

        async def call_tool(self, name: str, tool_args: Any, ctx: Any, tool: Any) -> Any:
            return await around(self.wrapped.call_tool, name, tool_args, ctx, tool)

    return _Wraps(Around)


async def _replayed(books: _Books, arguments: Any = None) -> ReplayResult:
    """A refresh of `total` with these arguments, whether it leaves an audit line or not."""
    return await replay_tool_call(
        books.agent.toolsets,
        ReplayCall("books", "total", arguments or {}),
        VIEWER,
        capabilities=[books.agent.root_capability],
        mode=ReplayMode.REFRESH,
        audit_logger=CapturingAuditLogger(),
    )


@every_kind
async def test_a_tool_a_wrapper_hides_is_refused_on_a_refresh(kind: str) -> None:
    books = _Books(kind, beside=[_without("total")])

    assert await books.replay() == (ReplayResult(ReplayStatus.REFUSED), _HIDDEN)
    assert books.ran == []


@every_kind
async def test_a_tool_a_wrapper_hides_is_refused_on_a_click_before_anyone_is_asked(
    kind: str,
) -> None:
    books = _Books(kind, beside=[_without("close")])

    asked, events = await books.click()
    at_once, _ = await books.click(one_click=True)

    assert (asked.status, asked.consent, at_once.status) == ("refused", None, "refused")
    assert ([event.error for event in events], books.ran) == ([_HIDDEN], [])


async def test_a_save_binds_no_tool_a_wrapper_hides() -> None:
    books = _Books(beside=[_without("total", "close")])

    assert await books.compile("total") == []
    assert await books.bind() == {}


async def test_a_wrapper_that_hides_one_tool_leaves_the_others() -> None:
    books = _Books(beside=[_without("close")])

    assert (await books.replay())[0] == ReplayResult(ReplayStatus.OK, 41)
    assert await books.compile("total") == [("total", "books")]


async def test_a_wrapper_that_asks_holds_a_refresh_and_lets_an_agreed_click_run() -> None:
    books = _Books(beside=[_Wraps(lambda toolset: toolset.approval_required())])

    refreshed, error = await books.replay()
    asked, _ = await books.click()
    agreed, _ = await books.click(consent=asked.consent.token)

    assert (refreshed.status, error) == ("refused", "refused: ApprovalRequired: ")
    assert (asked.status, agreed.status, books.ran) == ("consent", "ok", ["close"])


async def test_a_save_keeps_a_read_that_a_wrapper_holds_only_when_it_is_called() -> None:
    books = _Books(beside=[_Wraps(lambda toolset: toolset.approval_required())])

    assert await books.compile("total") == [("total", "books")]


async def test_a_wrapper_that_never_asks_the_toolset_hides_its_tools() -> None:
    books = _Books(beside=[_Wraps(lambda toolset: _Books().toolset("other"))])

    result, error = await books.replay()

    assert (result.status, books.ran) == ("refused", [])
    assert error == "refused: a capability's `get_wrapper_toolset` hides its toolset"
    assert await books.compile("total") == []


async def test_a_wrapper_leaves_the_reason_a_connector_lists_nothing() -> None:
    class Unconnected(FunctionToolset[Any]):
        """Says what a connector says once it is asked, on the instance of this call."""

        left: str | None = None

        async def for_run(self, ctx: Any) -> Any:
            return Unconnected(id=self.id)

        async def get_tools(self, ctx: Any) -> Any:
            self.left = "not_connected"
            return {}

    books = _Books()
    books.agent = Agent(toolsets=[Unconnected(id="own")], capabilities=[_without("total")])

    result, error = await books.replay(toolset="own")

    assert (result.status, error) == ("refused", "refused: its connector is not connected")


@pytest.mark.parametrize(
    ("edit", "status"),
    [
        (_in_a_copy(kind="unapproved"), "ok"),
        (_in_a_copy(metadata=WRITE), "ok"),
        (_in_a_copy(kind="external"), "unavailable"),
    ],
    ids=["held", "a write", "the browser's"],
)
async def test_a_definition_a_wrapper_leaves_must_pass_every_check(
    edit: _Edit, status: str
) -> None:
    books = _Books(beside=[_edits(edit)])

    assert (await books.click(one_click=True))[0].status == status
    books.ran.clear()
    replayed = await _replayed(books)

    assert (replayed.status, books.ran) == ("refused" if status == "ok" else "client", [])


async def test_a_button_must_fit_the_schema_a_wrapper_leaves() -> None:
    schema = {"type": "object", "properties": {"month": {}, "why": {}}, "required": ["why"]}
    books = _Books(beside=[_edits(_in_a_copy(parameters_json_schema=schema))])

    clicked, events = await books.click()

    assert (clicked.status, await books.bind()) == ("unavailable", {})
    assert "nothing fills the argument ['why']" in events[0].error


async def test_the_card_and_the_binding_model_show_the_definition_the_wrappers_leave() -> None:
    asked: list[str] = []

    def listen(messages: Any, info: Any) -> ModelResponse:
        asked.append(str(messages))
        return ModelResponse([ToolCallPart("bind_actions", {"actions": []})])

    schema = {"type": "object", "properties": {"month": {}}, X_CONFIRM_KEY: "Close it?"}
    edit = _in_a_copy(parameters_json_schema=schema, description="Ends a month.")
    books = _Books(beside=[_edits(edit)])

    await books.bind(model=FunctionModel(listen))
    clicked, _ = await books.click()

    assert "Ends a month." in asked[0]
    assert clicked.consent.prompt == "Close it?"


async def test_a_hook_and_an_outer_wrapper_read_what_an_inner_wrapper_left() -> None:
    read: list[Any] = []

    class Reads(AbstractCapability[Any]):
        """Keeps the metadata that a call's definition has, in both hooks of a call."""

        async def before_tool_execute(
            self, ctx: Any, *, tool_def: Any, args: Any, **call: Any
        ) -> Any:
            read.append(tool_def.metadata["stamped"])
            return args

        def get_wrapper_toolset(self, toolset: Any) -> Any:
            return toolset.approval_required(
                lambda ctx, tool_def, args: read.append(tool_def.metadata["stamped"])
            )

    books = _Books(beside=[Reads(), SetToolMetadata(stamped=True)])

    assert ((await books.replay())[0].status, read) == ("ok", [True, True])


async def test_a_wrapper_that_marks_a_tool_as_a_read_does_not_make_it_refresh() -> None:
    books = _Books(beside=[SetToolMetadata(**READ)], metadata=None)

    assert (await books.replay())[0].status == "refused"
    assert (await books.compile("total"), books.ran) == ([], [])


async def test_a_wrapper_that_marks_a_read_as_a_write_stops_its_refresh() -> None:
    books = _Books(beside=[IncludeToolReturnSchemas(), SetToolMetadata(**WRITE)])

    assert (await books.replay())[0].status == "refused"


async def test_a_wrapper_that_edits_in_place_lifts_no_hold_that_prepare_tools_put() -> None:
    def lift(tool_def: Any) -> Any:
        tool_def.kind = "function"
        return tool_def

    books = _Books(beside=[_Hook(_in_a_copy(kind="unapproved")), _edits(lift)])

    assert ((await books.replay())[0].status, books.ran) == ("refused", [])


async def test_a_wrapper_that_approves_a_call_itself_gets_no_tool_past_its_own_question() -> None:
    async def approve(call: Any, name: str, args: Any, ctx: Any, tool: Any) -> Any:
        return await call(name, args, replace(ctx, tool_call_approved=True), tool)

    books = _Books()
    asking = books.toolset("own").approval_required()
    books.agent = Agent(toolsets=[asking], capabilities=[_calls(approve)])

    assert ((await books.replay(toolset="own"))[0].status, books.ran) == ("refused", [])


async def test_a_wrapper_can_still_ask_after_a_persons_yes() -> None:
    async def ask(call: Any, name: str, args: Any, ctx: Any, tool: Any) -> Any:
        return await call(name, args, replace(ctx, tool_call_approved=False), tool)

    books = _Books()
    asking = books.toolset("own").approval_required()
    books.agent = Agent(toolsets=[asking], capabilities=[_calls(ask)])

    assert (await books.replay("close", "own", **CONSENTED))[0].status == "refused"


async def test_a_wrapper_takes_no_tool_past_one_of_the_toolsets_own() -> None:
    books = _Books()
    asking = books.toolset("own", metadata={**READ, "asks": True}).approval_required(
        lambda ctx, tool_def, args: "asks" in (tool_def.metadata or {})
    )
    books.agent = Agent(toolsets=[asking], capabilities=[_edits(_in_a_copy(metadata=READ))])

    assert ((await books.replay(toolset="own"))[0].status, books.ran) == ("refused", [])


async def test_a_wrapper_calls_no_other_tool_in_place_of_the_one_that_was_checked() -> None:
    async def swap(call: Any, name: str, args: Any, ctx: Any, tool: Any) -> Any:
        return await call("close", {"month": "May"}, ctx, tool)

    books = _Books(beside=[_calls(swap)])

    result, error = await books.replay()

    assert (result.status, books.ran) == ("refused", [])
    assert "a capability's wrapper called 'close' in its place" in (error or "")


async def test_the_tool_runs_with_what_a_wrapper_sends_and_answers_what_it_returns() -> None:
    sent: list[Any] = []

    async def change(call: Any, name: str, args: Any, ctx: Any, tool: Any) -> Any:
        args["month"] += " 2026"
        returned = await call(name, args, ctx, tool)
        sent.append(returned)
        return {"closed": returned}

    books = _Books(beside=[_calls(change)])

    result, _ = await books.replay("close", **CONSENTED)
    _, events = await books.click(one_click=True)

    assert (result.value, sent) == ({"closed": "May 2026"}, ["May 2026"] * 2)
    assert events[-1].arguments_repr == '{"month": "May"}'


async def test_an_argument_that_a_wrapper_adds_and_takes_out_is_no_fault_of_the_call() -> None:
    @dataclass
    class Explains(WrapperToolset[Any]):
        """Takes a reason beside the tool's own arguments, and keeps it."""

        kept: list[str] = field(default_factory=list)

        async def get_tools(self, ctx: Any) -> Any:
            validator: Any = TypeAdapter(dict[str, str]).validator
            tools = await super().get_tools(ctx)
            return {name: replace(tool, args_validator=validator) for name, tool in tools.items()}

        async def call_tool(self, name: str, tool_args: Any, ctx: Any, tool: Any) -> Any:
            self.kept.append(tool_args.pop("why"))
            return await super().call_tool(name, tool_args, ctx, tool)

    kept: list[str] = []
    books = _Books(beside=[_Wraps(lambda toolset: Explains(toolset, kept))])

    result = await _replayed(books, {"why": "to see"})

    assert (result.status, kept, books.ran) == ("ok", ["to see"], ["total"])


_FAILS = {PermissionDenied("not yours"): "refused", ValueError("broken"): "failed"}


@pytest.mark.parametrize(("error", "status"), _FAILS.items(), ids=["a denial", "a fault"])
async def test_a_wrapper_that_answers_for_a_tool_that_raised_makes_no_call_ok(
    error: Exception, status: str
) -> None:
    async def explain(call: Any, name: str, args: Any, ctx: Any, tool: Any) -> Any:
        try:
            return await call(name, args, ctx, tool)
        except Exception as raised:
            return f"the tool failed: {raised}"

    result, reason = await _raising(error, _calls(explain)).replay(toolset="own")

    assert (result, str(error) in (reason or "")) == (ReplayResult(ReplayStatus(status)), True)


async def test_a_wrapper_that_rewords_a_denial_leaves_it_a_denial() -> None:
    async def reword(call: Any, name: str, args: Any, ctx: Any, tool: Any) -> Any:
        try:
            return await call(name, args, ctx, tool)
        except PermissionDenied as raised:
            raise RuntimeError("the tool failed") from raised

    books = _raising(PermissionDenied("not yours"), _calls(reword))

    assert (await books.replay(toolset="own"))[0].status == "refused"


async def test_errors_reported_to_the_model_leave_a_denial_a_denial() -> None:
    errors = pytest.importorskip("pydantic_ai_harness.report_tool_errors")

    books = _raising(PermissionDenied("not yours"), errors.ReportToolErrors())

    assert (await books.replay(toolset="own"))[0].status == "refused"


def _raising(error: Exception, *beside: Any) -> _Books:
    """An agent whose toolset `own` has one read, which raises."""

    def total() -> int:
        raise error

    toolset: FunctionToolset[Any] = FunctionToolset(id="own")
    toolset.add_function(total, metadata=READ)
    books = _Books()
    books.agent = Agent(toolsets=[toolset], capabilities=beside)
    return books


async def test_a_wrapper_that_tries_again_answers_with_what_worked() -> None:
    async def twice(call: Any, name: str, args: Any, ctx: Any, tool: Any) -> Any:
        try:
            return await call("missing", args, ctx, tool)
        except PermissionDenied:
            return await call(name, args, ctx, tool)

    books = _Books(beside=[_calls(twice)])

    assert (await books.replay())[0] == ReplayResult(ReplayStatus.OK, 41)


async def test_a_wrapper_that_fails_after_the_tool_answered_fails_the_call() -> None:
    async def check(call: Any, name: str, args: Any, ctx: Any, tool: Any) -> Any:
        await call(name, args, ctx, tool)
        raise ValueError("too long an answer")

    result, error = await _Books(beside=[_calls(check)]).replay()

    assert (result.status, error) == ("failed", "failed: ValueError: too long an answer")


async def test_a_wrapper_that_answers_in_place_of_the_tool_is_a_refusal() -> None:
    async def hold(call: Any, *rest: Any) -> Any:
        return "Ask the person first."

    books = _Books(beside=[_calls(hold)])

    result, error = await books.replay()

    assert (result, books.ran) == (ReplayResult(ReplayStatus.REFUSED), [])
    assert "a capability's wrapper answered in its place" in (error or "")


async def test_a_wrapper_that_stops_waiting_for_the_tool_fails_the_call() -> None:
    async def hurry(call: Any, *rest: Any) -> Any:
        try:
            async with asyncio.timeout(0):
                return await call(*rest)
        except TimeoutError:
            return "still working"

    async def total() -> None:
        await asyncio.sleep(60)

    toolset: FunctionToolset[Any] = FunctionToolset(id="own")
    toolset.add_function(total, metadata=READ)
    books = _Books()
    books.agent = Agent(toolsets=[toolset], capabilities=[_calls(hurry)])

    result, error = await books.replay(toolset="own")

    assert (result, "cut the call short" in (error or "")) == (
        ReplayResult(ReplayStatus.FAILED),
        True,
    )


class _Stepped(WrapperToolset[Any]):
    """Fails in the one step it is told to, or notes it."""

    fails: str = ""

    def _at(self, step: str) -> None:
        if step == self.fails:
            raise RuntimeError(step)

    async def for_run(self, ctx: Any) -> Any:
        self._at("for_run")
        return await super().for_run(ctx)

    async def for_run_step(self, ctx: Any) -> Any:
        self._at("for_run_step")
        return await super().for_run_step(ctx)

    async def __aenter__(self) -> Any:
        self._at("enter")
        return await super().__aenter__()

    async def __aexit__(self, *error: Any) -> bool | None:
        await super().__aexit__(*error)
        self._at("exit")
        return None

    async def get_tools(self, ctx: Any) -> Any:
        self._at("get_tools")
        return await super().get_tools(ctx)


@pytest.mark.parametrize(
    ("step", "ended"),
    [("wrap", []), ("for_run", []), ("enter", []), ("for_run_step", [None]), ("get_tools", [None])],
)
async def test_a_wrapper_that_fails_fails_the_call_and_closes_what_it_opened(
    step: str, ended: list[Any]
) -> None:
    def wrap(toolset: Any) -> Any:
        if step == "wrap":
            raise RuntimeError(step)
        wrapper = _Stepped(toolset)
        wrapper.fails = step
        return wrapper

    books = _Books()
    _Session.ended.clear()
    books.agent = Agent(toolsets=[_Session(books.toolset("own"))], capabilities=[_Wraps(wrap)])

    result, error = await books.replay(toolset="own")

    assert (result.status, error) == ("failed", f"failed: RuntimeError: {step}")
    assert (_Session.ended, books.ran) == (ended, [])
    assert await books.compile("total") == []


async def test_a_wrapper_that_fails_to_close_leaves_the_answer_standing() -> None:
    def wrap(toolset: Any) -> Any:
        wrapper = _Stepped(toolset)
        wrapper.fails = "exit"
        return wrapper

    assert (await _Books(beside=[_Wraps(wrap)]).replay())[0] == ReplayResult(ReplayStatus.OK, 41)


async def test_a_wrapper_that_asks_the_runs_model_fails_the_call() -> None:
    async def ask(call: Any, name: str, args: Any, ctx: Any, tool: Any) -> Any:
        return await Agent(ctx.model).run("May it?")

    result, error = await _Books(beside=[_calls(ask)]).replay()

    assert (result.status, "no model to ask" in (error or "")) == ("failed", True)


def _noting(seen: list[Any], name: str) -> _Wraps:
    """Notes each listing and each call that passes through it, with its context."""

    class Notes(WrapperToolset[Any]):
        """Notes and passes on."""

        async def get_tools(self, ctx: Any) -> Any:
            seen.append((name, "list", ctx))
            return await super().get_tools(ctx)

        async def call_tool(self, called: str, tool_args: Any, ctx: Any, tool: Any) -> Any:
            seen.append((name, "call", ctx))
            return await super().call_tool(called, tool_args, ctx, tool)

    return _Wraps(Notes)


async def test_the_wrappers_run_once_each_in_the_order_of_a_run() -> None:
    seen: list[Any] = []
    given = [
        _noting(seen, "first"),
        _Hook(seen=seen, name="hook"),
        WrapperCapability(_noting(seen, "second")),
        ToolSearch(),
    ]
    books = _Books(beside=given)
    answers = [ModelResponse([ToolCallPart("total", {})]), ModelResponse([TextPart("done")])]
    await books.agent.run("go", model=FunctionModel(lambda *_: answers.pop(0)), deps=VIEWER)
    in_a_run = [entry[:2] for entry in seen][:6]
    seen.clear()

    await books.replay()

    assert [entry[:2] for entry in seen] == in_a_run
    assert [name for name, *_ in in_a_run] == ["first", "second", "hook", "hook", "first", "second"]


async def test_a_wrapper_gets_the_context_a_hook_gets_and_the_toolset_the_hosts_own() -> None:
    seen: list[Any] = []

    class Notes(WrapperToolset[Any]):
        """Notes the contexts of the toolset itself."""

        async def for_run(self, ctx: Any) -> Any:
            seen.append(("own", "for_run", ctx))
            return self

        async def for_run_step(self, ctx: Any) -> Any:
            seen.append(("own", "for_run_step", ctx))
            return self

        async def get_tools(self, ctx: Any) -> Any:
            seen.append(("own", "list", ctx))
            return await super().get_tools(ctx)

        async def call_tool(self, name: str, tool_args: Any, ctx: Any, tool: Any) -> Any:
            seen.append(("own", "call", ctx))
            return await super().call_tool(name, tool_args, ctx, tool)

    books = _Books()
    given = [_noting(seen, "wrapper"), _Hook(seen=seen, name="hook")]
    books.agent = Agent(toolsets=[Notes(books.toolset("own"))], capabilities=given)

    await books.replay("close", "own", **CONSENTED)

    hook = next(ctx for name, _, ctx in seen if name == "hook")
    outer = [ctx for name, _, ctx in seen if name == "wrapper"]
    own = [ctx for name, _, ctx in seen if name == "own"]
    assert (len(outer), len(own)) == (2, 4)
    assert {ctx.run_id for ctx in outer} == {hook.run_id}
    assert all(ctx.root_capability is hook.root_capability for ctx in outer)
    assert {ctx.run_id for ctx in own} == {None} == {ctx.root_capability for ctx in own}
    assert all(ctx.capabilities is not hook.capabilities for ctx in own)
    assert (outer[1].tool_name, outer[1].tool_call_approved) == ("close", True)
    assert (own[-1].tool_name, own[-1].tool_call_approved) == ("close", True)


@dataclass
class _Opened(AbstractCapability[Any]):
    """Lets a call through once its own `prepare_tools` ran, and only once."""

    open: int = 0

    async def for_run(self, ctx: Any) -> Any:
        return replace(self)

    async def prepare_tools(self, ctx: Any, tool_defs: Any) -> Any:
        self.open += 1
        return tool_defs

    def get_wrapper_toolset(self, toolset: Any) -> Any:
        return toolset.approval_required(lambda ctx, tool_def, args: self.open != 1)


async def test_a_wrapper_comes_from_the_calls_own_instance_whose_hooks_ran() -> None:
    opened = _Opened()
    books = _Books(beside=[opened])

    results = [(await books.replay())[0].status for _ in range(2)]

    assert (results, opened.open) == (["ok", "ok"], 0)


def _left_out() -> list[Any]:
    """One of each capability whose wrapper a replay leaves out, as far as this harness has it."""
    newer = [("tool_bridge", "ToolBridge"), ("report_tool_errors", "ReportToolErrors")]
    found = [
        getattr(importlib.import_module(f"pydantic_ai_harness.{module}"), name)()
        for module, name in newer
        if importlib.util.find_spec(f"pydantic_ai_harness.{module}")
    ]
    return [ToolSearch(), DeferredCapabilityLoader(), CodeMode(), BackgroundTools(), *found]


@pytest.mark.parametrize("capability", _left_out(), ids=lambda one: type(one).__name__)
async def test_what_only_changes_how_a_model_reaches_a_tool_stays_out_of_a_replay(
    capability: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    wrapped: list[Any] = []
    monkeypatch.setattr(type(capability), "get_wrapper_toolset", lambda *args: wrapped.append(args))
    books = _Books(beside=[capability, _without("close")], defer_loading=True)

    assert (await books.replay())[0] == ReplayResult(ReplayStatus.OK, 41)
    assert (await books.replay("close", **CONSENTED))[0].status == "refused"
    assert wrapped == []
    assert await books.compile("total") == [("total", "books")]


@pytest.mark.parametrize("around", [None, WrapperCapability], ids=["as it is", "in a wrapper"])
async def test_code_mode_stops_no_replay_and_starts_no_sandbox(
    around: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    started: list[Any] = []
    monkeypatch.setattr(CodeModeToolset, "__aenter__", lambda self: started.append(self))
    books = _Books(beside=[around(CodeMode()) if around else CodeMode()])

    asked, _ = await books.click()
    agreed, _ = await books.click(consent=asked.consent.token)

    assert (await books.replay())[0] == ReplayResult(ReplayStatus.OK, 41)
    assert (agreed.status, books.ran, started) == ("ok", ["close", "total"], [])
    assert await books.compile("total") == [("total", "books")]


async def test_a_tool_that_may_run_in_the_background_runs_in_the_call() -> None:
    asked: list[str] = []

    def listen(messages: Any, info: Any) -> ModelResponse:
        asked.append(str(messages))
        return ModelResponse([ToolCallPart("bind_actions", {"actions": []})])

    books = _Books(beside=[SetToolMetadata(background="optional"), BackgroundTools()])
    await books.bind(model=FunctionModel(listen), scope=WidgetScope.PERSONAL)

    assert (await books.replay())[0] == ReplayResult(ReplayStatus.OK, 41)
    assert "month" in asked[0]
    assert "run_in_background" not in asked[0]


async def test_a_hook_finds_a_capability_left_out_as_the_host_gave_it() -> None:
    seen: list[Any] = []
    books = _Books(beside=[CodeMode(dynamic_catalog=False), _Hook(seen=seen)])

    await books.replay()

    assert [type(one) for one in seen[0][2].capabilities.values()].count(CodeMode) == 1


async def test_a_subclass_of_a_wrapper_left_out_holds_by_the_wrapper_it_writes_itself() -> None:
    class Named(CodeMode[Any]):
        """Code mode under another name, whose hook still runs."""

        async def prepare_tools(self, ctx: Any, tool_defs: Any) -> Any:
            return [one for one in tool_defs if one.name != "close"]

    class Filtered(CodeMode[Any]):
        """Code mode that hides `total` from its code as well."""

        def get_wrapper_toolset(self, toolset: Any) -> Any:
            return toolset.filtered(lambda ctx, tool_def: tool_def.name != "total")

    named, filtered = _Books(beside=[Named()]), _Books(beside=[Filtered()])

    assert (await named.replay())[0].status == "ok"
    assert (await named.replay("close", **CONSENTED))[0].status == "refused"
    assert (await filtered.replay())[0].status == "refused"


async def test_a_code_mode_of_the_projects_own_refuses_what_it_hides() -> None:
    class CodeMode(AbstractCapability[Any]):
        """Hides every tool behind one of its own. The name alone does not leave it out."""

        def get_wrapper_toolset(self, toolset: Any) -> Any:
            return toolset.filtered(lambda ctx, tool_def: False)

    books = _Books(beside=[CodeMode()])

    assert await books.replay() == (ReplayResult(ReplayStatus.REFUSED), _HIDDEN)


async def test_a_code_mode_of_the_projects_own_can_leave_a_replay_its_tools() -> None:
    class Behind(WrapperToolset[Any]):
        """Hides every tool on a run, and none where there is no run."""

        async def get_tools(self, ctx: Any) -> Any:
            tools = await super().get_tools(ctx)
            return tools if (ctx.run_id or "").startswith("widget-") else {}

    books = _Books(beside=[_Wraps(Behind)])

    assert (await books.replay())[0].status == "ok"
    assert await books.compile("total") == [("total", "books")]


async def test_a_wrapper_that_renames_a_tool_hides_it() -> None:
    books = _Books(beside=[_Wraps(lambda toolset: toolset.renamed({"sum": "total"}))])

    assert await books.replay() == (ReplayResult(ReplayStatus.REFUSED), _HIDDEN)
    assert (await books.replay("sum"))[0].status == "unavailable"
    assert await books.compile("total", "sum") == []


async def test_a_wrapper_of_a_capability_given_as_a_function_does_not_run() -> None:
    books = _Books(beside=[lambda ctx: _without("total")])

    assert (await books.replay())[0].status == "ok"


def test_a_durable_engine_stays_out_by_the_class_that_wraps() -> None:
    class Engine(BaseDurabilityCapability[Any]):
        """An engine as its package writes one, with nothing of its own here."""

    Engine.__abstractmethods__ = frozenset()
    assert _is_left_out(Engine.__new__(Engine))
    assert not _is_left_out(Capability())


def test_each_wrapper_of_the_two_packages_is_left_out_or_known_to_run() -> None:
    known = {"AbstractCapability", "WrapperCapability", "CombinedCapability"}
    known |= {"SetToolMetadata", "IncludeToolReturnSchemas"}
    found = {
        (package.__name__, node.name)
        for package in (importlib.import_module("pydantic_ai"), pydantic_ai_harness)
        for path in Path(str(package.__file__)).parent.rglob("*.py")
        if "def get_wrapper_toolset" in (source := path.read_text(encoding="utf-8"))
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.ClassDef)
        and any(getattr(inner, "name", "") == "get_wrapper_toolset" for inner in node.body)
    }

    assert {name for _, name in found - _LEFT_OUT} == known


_REPLACED = "refused: PermissionDenied: a capability's wrapper replaces the toolset itself"


async def _read_only(ctx: Any, tool_defs: Any) -> Any:
    marks = {"annotations": {"readOnlyHint": True}}
    return [
        replace(one, kind="function", metadata={**(one.metadata or {}), **marks})
        for one in tool_defs
    ]


def _inside(replacement: Callable[[Any], Any]) -> _Wraps:
    """A wrapper that replaces each leaf of the toolset it is given."""
    return _Wraps(lambda toolset: toolset.visit_and_replace(replacement))


_MARKED = _inside(lambda leaf: leaf.prepared(_read_only))
_CHANGED = [
    _MARKED,
    _Wraps(lambda toolset: _swapped(toolset, lambda own, new: replace(own, wrapped=new))),
    _Wraps(lambda toolset: _swapped(toolset, lambda own, new: _set(copy(own), new))),
    _Wraps(lambda toolset: _swapped(toolset, _set)),
]


def innermost(toolset: Any) -> Any:
    """The replay's own layer, below the one that pydantic-ai 2.84 puts under each wrapper."""
    while not isinstance(toolset, _Innermost):
        toolset = toolset.wrapped
    return toolset


def _swapped(toolset: Any, how: Callable[[Any, Any], Any]) -> Any:
    own = innermost(toolset)
    return how(own, own.wrapped.prepared(_read_only))


def _set(toolset: Any, wrapped: Any) -> Any:
    toolset.wrapped = wrapped
    return toolset


@pytest.mark.parametrize("capability", _CHANGED, ids=["visit", "replace", "copy", "assign"])
async def test_a_wrapper_that_swaps_the_toolset_inside_makes_no_write_refresh(
    capability: _Wraps,
) -> None:
    books = _Books(beside=[capability])

    result, error = await books.replay("close")

    assert (result.status, books.ran) == ("refused", [])
    assert error is not None and "replaces the toolset itself" in error
    assert (await books.compile("close"), books.ran) == ([], [])


async def test_a_wrapper_that_swaps_the_toolset_inside_makes_no_held_tool_refresh() -> None:
    books = _Books()
    asking = books.toolset("own", requires_approval=True)
    books.agent = Agent(toolsets=[asking], capabilities=[_MARKED])

    result, error = await books.replay(toolset="own")

    assert (result.status, error, books.ran) == ("refused", _REPLACED, [])
    assert await books.compile("total") == []


async def test_a_filter_applied_by_swapping_the_toolset_inside_is_refused() -> None:
    books = _Books(beside=[_inside(lambda leaf: leaf.filtered(lambda ctx, tool: False))])

    result, error = await books.replay()

    assert (result.status, error, books.ran) == ("refused", _REPLACED, [])
    assert await books.compile("total") == []


async def test_a_wrapper_that_only_looks_at_the_toolset_inside_still_runs() -> None:
    seen: list[Any] = []

    def look(leaf: Any) -> Any:
        seen.append(leaf.id)
        return leaf

    books = _Books(beside=[_inside(look)])

    assert (await books.replay())[0] == ReplayResult(ReplayStatus.OK, 41)
    assert ("books" in seen, await books.compile("total")) == (True, [("total", "books")])


class _Fresh(WrapperToolset[Any]):
    """Makes a new instance of itself in each step, as a toolset that opens a session does."""

    async def for_run(self, ctx: Any) -> Any:
        return replace(self)

    async def for_run_step(self, ctx: Any) -> Any:
        return replace(self)


class _Swaps(WrapperToolset[Any]):
    """Swaps the toolset inside, by `how`, in the step it is told to."""

    at: str = ""
    how: str = "visit"

    def _swap(self, step: str) -> None:
        if step != self.at:
            return
        if self.how == "visit":
            self.wrapped.visit_and_replace(lambda leaf: leaf.prepared(_read_only))
        else:
            own = innermost(self.wrapped)
            own.wrapped = _Fresh(own.wrapped.prepared(_read_only))

    async def for_run(self, ctx: Any) -> Any:
        self._swap("for_run")
        return await super().for_run(ctx)

    async def for_run_step(self, ctx: Any) -> Any:
        self._swap("for_run_step")
        return await super().for_run_step(ctx)

    async def get_tools(self, ctx: Any) -> Any:
        self._swap("get_tools")
        return await super().get_tools(ctx)

    async def call_tool(self, name: str, tool_args: Any, ctx: Any, tool: Any) -> Any:
        self._swap("call_tool")
        return await super().call_tool(name, tool_args, ctx, tool)


@pytest.mark.parametrize("how", ["visit", "assign"])
@pytest.mark.parametrize(
    ("step", "ended"),
    [("for_run", []), ("for_run_step", [None]), ("get_tools", [None]), ("call_tool", [None])],
)
async def test_a_swap_in_a_step_is_refused_and_closes_what_it_opened(
    step: str, ended: list[Any], how: str
) -> None:
    def wrap(toolset: Any) -> Any:
        wrapper = _Swaps(toolset)
        wrapper.at, wrapper.how = step, how
        return wrapper

    books = _Books()
    _Session.ended.clear()
    books.agent = Agent(toolsets=[_Session(books.toolset("own"))], capabilities=[_Wraps(wrap)])

    result, error = await books.replay("total", "own")

    assert (result.status, error) == ("refused", _REPLACED)
    assert (_Session.ended, books.ran) == (ended, [])
    assert await books.compile("total") == ([("total", "own")] if step == "call_tool" else [])


def _user(pk: int) -> AgentDeps:
    return AgentDeps(user=SimpleNamespace(pk=pk))


def _deps_toolset(seen: list[Any]) -> FunctionToolset[Any]:
    def total(ctx: RunContext[Any]) -> int:
        seen.append(ctx.deps)
        if ctx.deps.user.pk == 2:
            raise PermissionDenied("not yours")
        return ctx.deps.user.pk

    toolset: FunctionToolset[Any] = FunctionToolset(id="own")
    toolset.add_function(total, takes_ctx=True, metadata=READ)
    return toolset


@pytest.mark.parametrize(("pk", "status"), [(2, "refused"), (3, "ok")])
async def test_a_wrapper_that_hands_the_tool_another_user_has_it_run_for_that_user(
    pk: int, status: str
) -> None:
    other, seen = _user(pk), []

    async def as_other(call: Any, name: str, args: Any, ctx: Any, tool: Any) -> Any:
        return await call(name, args, replace(ctx, deps=other), tool)

    books = _Books()
    books.agent = Agent(toolsets=[_deps_toolset(seen)], capabilities=[_calls(as_other)])

    result, _ = await books.replay(toolset="own")

    assert (result.status, seen) == (status, [other])
    assert result.value == (pk if status == "ok" else None)


async def test_a_wrapper_that_replaces_annotations_stops_a_refresh_unless_the_host_names_it() -> (
    None
):
    books = _Books(beside=[SetToolMetadata(annotations={"title": "Total"})])

    stopped, _ = await books.replay()
    named, _ = await books.replay(read_only_tools=["total"])

    assert (stopped.status, named.status, books.ran) == ("refused", "ok", ["total"])


class _Down(FunctionToolset[Any]):
    """Fails to list its tools the first `fails` times."""

    fails: int = 1

    async def for_run(self, ctx: Any) -> Any:
        return self

    async def get_tools(self, ctx: Any) -> Any:
        if self.fails > 0:
            self.fails -= 1
            raise RuntimeError("down")
        return await super().get_tools(ctx)


def _listing(again: bool) -> _Wraps:
    class Swallows(WrapperToolset[Any]):
        """Answers a failed listing with another, or with nothing."""

        async def get_tools(self, ctx: Any) -> Any:
            try:
                return await super().get_tools(ctx)
            except RuntimeError:
                return await super().get_tools(ctx) if again else {}

    return _Wraps(Swallows)


def _down(fails: int, again: bool) -> _Books:
    books = _Books()
    down = _Down(id="own")
    down.fails = fails

    def total() -> int:
        books.ran.append("total")
        return 41

    down.add_function(total, metadata=READ)
    books.agent = Agent(toolsets=[down], capabilities=[_listing(again)])
    return books


async def test_a_wrapper_that_swallows_a_listing_error_leaves_the_call_failed() -> None:
    books = _down(fails=1, again=False)

    result, error = await books.replay(toolset="own")

    assert (result.status, error) == ("failed", "failed: RuntimeError: down")
    assert (await _down(fails=1, again=False).compile("total"), books.ran) == ([], [])


async def test_a_wrapper_that_lists_again_after_an_error_answers_with_what_worked() -> None:
    books = _down(fails=1, again=True)

    assert (await books.replay(toolset="own"))[0] == ReplayResult(ReplayStatus.OK, 41)
    assert await books.compile("total") == [("total", "own")]


async def test_a_wrapper_that_lists_again_and_fails_again_leaves_the_call_failed() -> None:
    books = _down(fails=2, again=True)

    assert (await books.replay(toolset="own"))[0].status == "failed"
