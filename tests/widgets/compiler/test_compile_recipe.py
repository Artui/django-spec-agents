from __future__ import annotations

import asyncio
import datetime
import json
import threading
from collections.abc import Mapping
from types import SimpleNamespace
from typing import Any

import pytest
from django_service_specs import Impersonating
from pydantic_ai.exceptions import ModelHTTPError, UnexpectedModelBehavior
from pydantic_ai.messages import ModelMessage, ModelMessagesTypeAdapter

from django_spec_agents import AgentDeps
from django_spec_agents.widgets.compiler import CompiledRecipe, CompileStatus, compile_recipe
from django_spec_agents.widgets.recipe import (
    PathOutcome,
    Recipe,
    RecipeEvaluator,
    dump_recipe,
    parse_recipe,
    resolve_arguments,
)
from tests.policy.audit.capturing_audit_logger import CapturingAuditLogger
from tests.widgets.compiler.utils import RENDERED, Writer, called, chat, draft, tools, user

EVALUATOR = RecipeEvaluator()
ORDERS = [
    {"id": 1, "customer": 7, "total": 120.5, "state": "open", "day": "2026-12-02"},
    {"id": 2, "customer": 8, "total": 80, "state": "open", "day": "2026-12-10"},
    {"id": 3, "customer": 7, "total": 4100, "state": "paid", "day": "2026-12-10"},
]
CUSTOMERS = [{"id": 7, "name": "Blue Harbour"}, {"id": 8, "name": "Quiet Mills"}]
SINCE = {"since": "2026-12-01"}
CHAT = chat(
    user("How are we doing this month?"),
    called("list_orders", {"items": ORDERS}, SINCE),
    called("list_customers", CUSTOMERS),
)
TOTAL = "$sum([calls.c1.items.total])"
TOP = (
    "($o := calls.c1.items; $c := calls.c2; $r := $c.{'name': name, "
    "'spent': ($id := id; $sum([$o[customer = $id].total]))}; [($r^(>spent))[[0..4]]])"
)
DATA = {"title": "This month", "total": 4300.5, "late": 2}


async def _compile(
    writer: Writer, data: Any = DATA, messages: Any = CHAT, **options: Any
) -> CompiledRecipe:
    return await compile_recipe(
        messages,
        "render",
        data,
        **{
            "model": writer.model,
            "evaluator": EVALUATOR,
            "timezone": "Europe/London",
            "toolsets": [tools("list_orders", "list_customers")],
            "deps": AgentDeps(user="saver"),
            "audit_logger": CapturingAuditLogger(),
            **options,
        },
    )


async def test_a_reshaped_widget_compiles_to_a_recipe_that_gives_its_data_again() -> None:
    data = {
        **DATA,
        "top": [{"name": "Blue Harbour", "spent": 4220.5}, {"name": "Quiet Mills", "spent": 80}],
    }
    paths = {"/total": TOTAL, "/late": "$count(calls.c1.items[state = 'open'])", "/top": TOP}
    writer = Writer(draft(paths, calls=["c1", "c2"]))

    compiled = await _compile(writer, data)

    assert (compiled.status, compiled.is_live) == (CompileStatus.COMPLETE, True)
    assert (compiled.bound, compiled.frozen) == (["/total", "/late", "/top"], ["/title"])
    assert [(c.tool, c.toolset, c.side, c.arguments) for c in compiled.recipe.calls] == [
        ("list_orders", "tools", "server", SINCE),
        ("list_customers", "tools", "server", {}),
    ]
    stored = parse_recipe(json.loads(json.dumps(dump_recipe(compiled.recipe))))
    results = {"c1": {"items": ORDERS}, "c2": CUSTOMERS}
    answers = EVALUATOR.evaluate(stored, results, at=RENDERED)
    assert {p: outcome.value for p, outcome in answers.items()} == {
        "/total": 4300.5,
        "/late": 2,
        "/top": data["top"],
    }


async def test_a_wrong_draft_is_told_where_it_differs_and_tried_again() -> None:
    writer = Writer(
        draft({"/total": "calls.c1.items[0].total", "/late": "$count(calls.c1.items)"}),
        draft({"/total": TOTAL, "/late": "$count(calls.c1.items[state = 'open'])"}),
    )

    compiled = await _compile(writer)

    assert "/total: it is 120.5, not 4300.5\n/late: it is 3, not 2" in writer.told(1)
    assert (compiled.status, compiled.drafts) == (CompileStatus.COMPLETE, 2)
    assert compiled.bound == ["/total", "/late"]


async def test_a_path_proven_in_any_draft_is_bound_though_the_model_then_fails() -> None:
    data = {**DATA, "orders": 3}
    open_orders = "$count(calls.c1.items[state = 'open'])"
    second = draft(
        {"/late": open_orders, "/orders": "$count(calls.c1.items)", "/total": "calls.c1.items[0]"}
    )
    writer = Writer(draft({"/total": TOTAL, "/late": "calls"}), second, RuntimeError("down"))

    compiled = await _compile(writer, data)

    assert compiled.status is CompileStatus.MODEL_FAILED
    assert (sorted(compiled.bound), compiled.frozen) == (["/late", "/orders", "/total"], ["/title"])
    assert compiled.recipe.calls[0].id == "c1"


async def test_the_third_draft_is_the_last_and_what_was_proven_stays_bound() -> None:
    wrong = draft({"/late": "$count(calls.c1.items)"})
    writer = Writer(draft({"/total": TOTAL, "/late": "0 * $count(calls)"}), wrong, wrong, wrong)

    compiled = await _compile(writer)

    assert len(writer.heard) == 3
    assert (compiled.status, compiled.drafts) == (CompileStatus.DRAFTS_SPENT, 3)
    assert (compiled.bound, compiled.frozen) == (["/total"], ["/late", "/title"])
    assert [call.id for call in compiled.recipe.calls] == ["c1"]
    assert "Proven, so send them again unchanged: /total" in writer.told(1)
    assert "Proven, so send them again unchanged: /total" in writer.told(2)
    assert "An earlier draft" not in writer.told(2)


async def test_a_path_that_loses_its_shape_gets_the_probes_message_and_stays_frozen() -> None:
    data = {"days": ["2026-12-10", "2026-12-10"], "total": 4300.5}
    bare = draft({"/days": "calls.c1.items[total != 120.5].day", "/total": TOTAL})
    writer = Writer(bare, bare, bare)

    compiled = await _compile(writer, data)

    assert "/days: With no rows it gives no answer" in writer.told(1)
    assert (compiled.status, compiled.frozen) == (CompileStatus.DRAFTS_SPENT, ["/days"])
    assert compiled.bound == ["/total"]


async def test_this_month_becomes_a_parameter_checked_at_the_time_of_the_chat() -> None:
    today = "$sum([calls.c1.items[day = $params.today].total])"
    writer = Writer(
        draft(
            {"/total": TOTAL, "/today": today},
            parameters={"from": {"kind": "month_start"}, "today": {"kind": "today"}},
            arguments=[("c1", "/since", "from")],
        )
    )

    compiled = await _compile(writer, {"total": 4300.5, "today": 4180})

    assert (compiled.status, compiled.frozen) == (CompileStatus.COMPLETE, [])
    assert datetime.datetime.now(datetime.UTC) - datetime.timedelta(days=2) > RENDERED
    later = datetime.datetime(2027, 3, 14, tzinfo=datetime.UTC)
    assert resolve_arguments(compiled.recipe, at=RENDERED) == {"c1": SINCE}
    assert resolve_arguments(compiled.recipe, at=later) == {"c1": {"since": "2027-03-01"}}


async def test_the_parameters_are_dated_in_the_savers_timezone() -> None:
    late = datetime.datetime(2026, 11, 30, 23, 30, tzinfo=datetime.UTC)
    messages = chat(*_split(CHAT[:-2], late), rendered=late)
    lifted = draft(
        {"/total": TOTAL},
        parameters={"from": {"kind": "month_start"}},
        arguments=[("c1", "/since", "from")],
    )

    for zone, parameters in {"Asia/Tokyo": ["from"], "UTC": []}.items():
        compiled = await _compile(Writer(*[lifted] * 3), messages=messages, timezone=zone)
        assert list(compiled.recipe.parameters) == parameters
        assert compiled.recipe.timezone == zone


def _split(messages: list[Any], at: datetime.datetime) -> list[list[Any]]:
    for message in messages:
        message = ModelMessagesTypeAdapter.validate_python(
            ModelMessagesTypeAdapter.dump_python([message])
        )[0]
        message.timestamp = at
        yield [message]


async def test_a_transcript_stored_without_times_lifts_nothing() -> None:
    stored = ModelMessagesTypeAdapter.dump_python(CHAT, mode="json")
    for message in stored:
        del message["timestamp"]
    lifted = draft(
        {"/total": TOTAL},
        parameters={"from": {"kind": "month_start"}},
        arguments=[("c1", "/since", "from")],
    )
    writer = Writer(lifted, draft({"/total": TOTAL}))

    compiled = await _compile(writer, messages=ModelMessagesTypeAdapter.validate_python(stored))

    assert "The date of the chat is not known" in writer.told(0)
    assert "The chat has no date, so use no parameter" in writer.told(1)
    assert (compiled.recipe.parameters, compiled.bound) == ({}, ["/total"])
    assert compiled.recipe.calls[0].argument_parameters == {}


async def test_malformed_drafts_and_plain_texts_count_as_drafts() -> None:
    writer = Writer("Here it is.", {"paths": 4}, "Done.", draft({"/total": TOTAL}))

    compiled = await _compile(writer)

    assert len(writer.heard) == 3
    assert (compiled.status, compiled.drafts) == (CompileStatus.DRAFTS_SPENT, 3)
    assert "list_type" in writer.told(2)


async def test_a_third_draft_of_the_wrong_shape_ends_the_run_quietly(
    caplog: pytest.LogCaptureFixture,
) -> None:
    compiled = await _compile(Writer(*[{"paths": "Blue Harbour"}] * 3))

    assert (compiled.status, compiled.is_live) == (CompileStatus.DRAFTS_SPENT, False)
    assert caplog.text == ""


async def test_one_answer_is_one_draft() -> None:
    wrong, right = draft({"/total": "$count(calls.c1)"}), draft({"/total": TOTAL})
    writer = Writer([wrong, right, {"paths": 4}], [wrong, {"paths": 4}], right)

    compiled = await _compile(writer)

    assert "Send one draft at a time" in writer.told(1)
    assert (compiled.drafts, compiled.status) == (3, CompileStatus.COMPLETE)


async def test_a_provider_that_fails_keeps_what_was_proven_and_logs_no_data(
    caplog: pytest.LogCaptureFixture,
) -> None:
    failure = ModelHTTPError(529, "scripted", body="Blue Harbour spent 4220.5")
    writer = Writer(draft({"/total": TOTAL, "/late": "$count(calls.c1.items)"}), failure)

    compiled = await _compile(writer)

    assert (compiled.status, compiled.bound) == (CompileStatus.MODEL_FAILED, ["/total"])
    assert (compiled.drafts, compiled.input_tokens > 0) == (1, True)
    assert "ModelHTTPError 529" in caplog.text and "_answer" in caplog.text
    assert "Blue Harbour" not in caplog.text


@pytest.mark.parametrize(
    "answers", [[UnexpectedModelBehavior("cut off")], [draft({"/total": "1"})] * 2 + [OSError()]]
)
async def test_an_odd_first_answer_and_a_failed_last_one_are_the_models_failure(
    answers: list[Any],
) -> None:
    assert (await _compile(Writer(*answers))).status is CompileStatus.MODEL_FAILED


async def test_a_bug_on_the_last_draft_is_not_called_a_spent_draft(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    wrong, evaluator = draft({"/total": "$count(calls.c1)"}), RecipeEvaluator()
    answers = iter([{"/total": PathOutcome(value=1)}] * 2)
    monkeypatch.setattr(evaluator, "evaluate", lambda *a, **k: next(answers, None))

    compiled = await _compile(Writer(wrong, wrong, wrong), evaluator=evaluator)

    assert (compiled.drafts, compiled.status) == (3, CompileStatus.MODEL_FAILED)


async def test_a_model_that_cannot_be_built_is_the_models_failure(
    caplog: pytest.LogCaptureFixture,
) -> None:
    compiled = await _compile(Writer(), model="nobody:nothing")

    assert (compiled.status, compiled.model) == (CompileStatus.MODEL_FAILED, "nobody:nothing")
    assert (compiled.frozen, compiled.drafts) == ([""], 0)
    assert "nobody" in caplog.text


@pytest.mark.parametrize("data", [{}, [], None, "text", {"": 1, "total": 4300.5}])
async def test_data_no_pointer_can_name_asks_no_model(data: Any) -> None:
    writer = Writer()

    compiled = await _compile(writer, data)

    assert (compiled.status, compiled.is_live) == (CompileStatus.NO_CALLS, False)
    assert (compiled.recipe.calls, compiled.bound, compiled.frozen) == ([], [], [""])
    assert writer.heard == []


async def test_a_chat_with_no_call_to_refresh_asks_no_model() -> None:
    writer = Writer()

    compiled = await _compile(writer, toolsets=[tools("list_orders", metadata=None)])

    assert (compiled.status, compiled.frozen) == (CompileStatus.NO_CALLS, [""])
    assert (writer.heard, compiled.drafts) == ([], 0)


async def test_a_list_is_bound_through_its_items() -> None:
    compiled = await _compile(Writer(draft({"/0": TOTAL})), [4300.5, "a note"])

    assert (compiled.bound, compiled.frozen) == (["/0"], ["/1"])


async def test_an_unknown_timezone_is_the_callers_mistake() -> None:
    with pytest.raises(ValueError, match="unknown timezone"):
        await _compile(Writer(), timezone="Mars/Olympus")


def _many(count: int) -> tuple[list[ModelMessage], dict[str, Any], dict[str, Any]]:
    """A chat of `count` calls, data with one value of each, and a draft that binds them all."""
    ids = range(1, count + 1)
    made = [called("list_orders", [{"total": 1000 + n}], {"shop": n}) for n in ids]
    paths = {f"/t{n}": (f"$sum([calls.c{n}.total])", [f"c{n}"]) for n in ids}
    return chat(user("Every shop?"), *made), {f"t{n}": 1000 + n for n in ids}, draft(paths)


async def test_a_higher_limit_binds_a_widget_fed_by_twelve_calls() -> None:
    messages, data, whole = _many(12)
    writer = Writer(whole)

    compiled = await _compile(writer, data, messages, call_limit=12)

    assert (compiled.status, compiled.frozen) == (CompileStatus.COMPLETE, [])
    assert compiled.bound == [f"/t{n}" for n in range(1, 13)]
    assert len(compiled.recipe.calls) == 12
    assert writer.info is not None
    assert "12 different calls" in (writer.info.instructions or "")


async def test_by_default_a_widget_fed_by_twelve_calls_binds_eight() -> None:
    messages, data, whole = _many(12)
    writer = Writer(whole, whole, whole)

    compiled = await _compile(writer, data, messages)

    assert [call.id for call in compiled.recipe.calls] == [f"c{n}" for n in range(1, 9)]
    assert sorted(compiled.frozen) == ["/t10", "/t11", "/t12", "/t9"]
    assert "/t9: the draft reads over 8 calls with it" in writer.told(1)
    assert writer.info is not None
    assert " 8 different calls" in (writer.info.instructions or "")


async def test_a_recipe_of_twelve_calls_is_read_whatever_the_limit_is_now() -> None:
    messages, data, whole = _many(12)
    compiled = await _compile(Writer(whole), data, messages, call_limit=12)

    stored = parse_recipe(json.loads(json.dumps(dump_recipe(compiled.recipe))))

    results = {f"c{n}": [{"total": n}] for n in range(1, 13)}
    answers = EVALUATOR.evaluate(stored, results, at=RENDERED)
    assert [outcome.value for outcome in answers.values()] == [*range(1, 13)]


@pytest.mark.parametrize(("limit", "shown"), [(8, 20), (20, 20), (21, 21), (50, 25)])
async def test_a_limit_above_twenty_shows_the_model_as_many_calls(limit: int, shown: int) -> None:
    messages, data, _ = _many(25)
    writer = Writer(draft({}))

    await _compile(writer, data, messages, call_limit=limit)

    assert writer.told(0).count('"tool":"list_orders"') == shown


@pytest.mark.parametrize("limit", [-1, 0, 51])
async def test_a_limit_no_recipe_can_have_is_the_callers_mistake(limit: int) -> None:
    audit = CapturingAuditLogger()

    with pytest.raises(ValueError, match=f"call_limit must be from 1 to 50, not {limit}"):
        await _compile(Writer(), call_limit=limit, audit_logger=audit)

    assert audit.events == []


async def test_a_limit_of_one_is_the_least() -> None:
    messages, data, whole = _many(2)

    compiled = await _compile(Writer(whole, whole, whole), data, messages, call_limit=1)

    assert (compiled.bound, compiled.frozen) == (["/t1"], ["/t2"])


async def test_where_no_child_can_start_the_compile_stops_at_once() -> None:
    writer = Writer(draft({"/total": TOTAL}))

    compiled = await _compile(writer, evaluator=RecipeEvaluator(interpreter="/nowhere/python"))

    assert (compiled.status, compiled.bound) == (CompileStatus.UNAVAILABLE, [])
    assert compiled.drafts == 1


class _Limit:
    """The compile's time limit, passed when the test says so and never by the clock."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self._loop = asyncio.get_running_loop()
        self._timeouts: list[asyncio.Timeout] = []
        real = asyncio.timeout

        def endless(seconds: float) -> asyncio.Timeout:
            self._timeouts.append(real(None))
            return self._timeouts[-1]

        monkeypatch.setattr(asyncio, "timeout", endless)

    def expire(self) -> None:
        """Safe to call from the evaluator's thread."""
        self._loop.call_soon_threadsafe(self._timeouts[0].reschedule, self._loop.time())


async def test_a_model_still_writing_at_the_deadline_leaves_what_was_proven_bound(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    limit = _Limit(monkeypatch)

    async def stall() -> None:
        limit.expire()
        await asyncio.Event().wait()

    audit = CapturingAuditLogger()
    first = draft({"/total": TOTAL, "/late": "$count(calls.c1.items)"})

    compiled = await _compile(Writer(first, stall), audit_logger=audit)

    assert (compiled.status, compiled.bound) == (CompileStatus.TIMED_OUT, ["/total"])
    assert (compiled.frozen, compiled.drafts) == (["/late", "/title"], 1)
    assert audit.events[0].error == "timed_out"


class _Stuck(RecipeEvaluator):
    """Passes the limit in its first run, which ends only when the test lets it."""

    def __init__(self, limit: _Limit) -> None:
        super().__init__()
        self.runs = 0
        self.let_go, self.ended = threading.Event(), threading.Event()
        self._limit = limit

    def evaluate(
        self, recipe: Recipe, results: Mapping[str, Any], *, at: datetime.datetime
    ) -> dict[str, PathOutcome]:
        self.runs += 1
        self._limit.expire()
        self.let_go.wait(60)
        self.ended.set()
        return {pointer: PathOutcome(value=4300.5) for pointer in recipe.paths}


def test_an_evaluation_still_running_at_the_deadline_is_left_behind_by_a_sync_caller_too(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def save() -> tuple[CompiledRecipe, _Stuck]:
        evaluator = _Stuck(_Limit(monkeypatch))
        writer = Writer(draft({"/total": TOTAL}))
        return await _compile(writer, evaluator=evaluator), evaluator

    compiled, evaluator = asyncio.run(save())

    assert not evaluator.ended.is_set()
    assert (compiled.status, compiled.bound, evaluator.runs) == (CompileStatus.TIMED_OUT, [], 1)
    evaluator.let_go.set()


async def test_no_evaluation_starts_after_the_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    evaluator = _Stuck(_Limit(monkeypatch))
    writer = Writer(*[draft({"/total": TOTAL})] * 3)

    compiled = await _compile(writer, evaluator=evaluator, timeout=0.0)

    assert (evaluator.runs, compiled.bound) == (0, [])
    assert "/total: no answer: there was no time left to try it" in writer.told(1)


async def test_the_time_limit_is_the_one_asked_for(monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[float] = []
    real = asyncio.timeout
    monkeypatch.setattr(asyncio, "timeout", lambda s: asked.append(s) or real(None))

    await _compile(Writer(draft({"/total": TOTAL})))
    await _compile(Writer(draft({"/total": TOTAL})), timeout=7.0)

    assert [seconds for seconds in asked if seconds != 10.0] == [60.0, 7.0]


async def test_a_cancelled_save_stays_cancelled_and_is_still_audited() -> None:
    audit = CapturingAuditLogger()

    async def stall() -> None:
        task.cancel()
        await asyncio.Event().wait()

    task = asyncio.create_task(_compile(Writer(stall), audit_logger=audit))
    with pytest.raises(asyncio.CancelledError):
        await task
    assert [(event.success, event.error) for event in audit.events] == [(False, "interrupted")]


async def test_one_audit_line_says_what_the_save_cost_and_counts_the_paths() -> None:
    audit = CapturingAuditLogger()
    deps = AgentDeps(
        user="saver", ip_address="203.0.113.9", principal="bot", chain=(("agent", "triage"),)
    )

    compiled = await _compile(
        Writer(draft({"/total": TOTAL})), audit_logger=audit, deps=deps, organization_id="org"
    )

    [event] = audit.events
    assert json.loads(event.arguments_repr) == {
        "model": "scripted",
        "drafts": 1,
        "input_tokens": compiled.input_tokens,
        "output_tokens": compiled.output_tokens,
        "bound": 1,
        "frozen": 2,
    }
    assert "/total" not in event.arguments_repr and "/title" not in event.arguments_repr
    assert compiled.output_tokens > 0
    assert (event.tool_name, event.started_by) == ("widget.compile", "widget")
    assert (event.success, event.error) == (True, None)
    assert (event.organization_id, event.ip_address) == ("org", "203.0.113.9")
    assert (event.chain, event.impersonated) == ((("agent", "triage"),), None)
    assert event.duration_ms > 0


async def test_the_audit_line_names_whom_an_impersonated_save_was_for() -> None:
    audit = CapturingAuditLogger()
    staff = SimpleNamespace(pk=1)
    deps = AgentDeps(user=staff, principal=Impersonating(staff, "ana"))

    await _compile(Writer(draft({"/total": TOTAL})), audit_logger=audit, deps=deps)

    [event] = audit.events
    assert (event.impersonated, event.chain) == (("user", "ana"), None)
    assert (event.user_id, event.clearance) == ("1", None)


async def test_an_audit_sink_that_raises_loses_its_line_and_nothing_else() -> None:
    class Broken:
        def record(self, event: Any) -> None:
            raise OSError("full")

    compiled = await _compile(Writer(draft({"/total": TOTAL})), audit_logger=Broken())

    assert compiled.bound == ["/total"]


async def test_a_long_ask_is_cut_short() -> None:
    writer = Writer(draft({}))

    await _compile(writer, messages=chat(user("w" * 5_000), called("list_customers", [])))

    assert writer.told(0).count("w" * 2_000) == 1
    assert "w" * 2_001 not in writer.told(0)


async def test_the_model_reads_the_rules_the_ask_the_dates_the_calls_and_the_data() -> None:
    writer = Writer(draft({"/total": TOTAL}))

    await _compile(writer)

    assert writer.info is not None
    assert [tool.name for tool in writer.info.output_tools] == ["try_recipe"]
    assert writer.info.function_tools == []
    rules = writer.info.instructions or ""
    for rule in [
        "Compute, never copy: write no value of the data or of the results",
        "Always answer a value",
        "Write rows",
        "no rows should say",
        "$eval are refused",
        'An amount may be a text such as "1234.50": put $number',
        "never compute from it",
        "raw_values true",
    ]:
        assert rule in rules
    assert "{{" not in rules and "You have 3 drafts" in rules
    prompt = writer.told(0)
    assert "The person asked:\nHow are we doing this month?" in prompt
    assert "a Thursday in Europe/London" in prompt and "month_start = 2026-12-01" in prompt
    assert "now = 2026-12-10T12:00:00+00:00" in prompt
    assert '{"id":"c1","tool":"list_orders","arguments":{"since":"2026-12-01"},"result":' in prompt
    assert prompt.endswith(json.dumps(DATA, separators=(",", ":")))
