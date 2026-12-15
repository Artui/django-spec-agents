from __future__ import annotations

import datetime
import time
from collections.abc import Mapping
from typing import Any

import pytest
from pydantic import TypeAdapter, ValidationError
from pydantic_ai import ModelRetry, RunContext
from pydantic_ai.models.test import TestModel
from pydantic_ai.usage import RunUsage

from django_spec_agents.widgets.compiler.draft_trials import DraftTrials
from django_spec_agents.widgets.compiler.types.compile_status import CompileStatus
from django_spec_agents.widgets.compiler.types.evidence import Evidence
from django_spec_agents.widgets.compiler.types.recipe_draft import RecipeDraft
from django_spec_agents.widgets.compiler.utils import telling_figures, telling_strings
from django_spec_agents.widgets.recipe import (
    PathOutcome,
    Recipe,
    RecipeCall,
    RecipeError,
    RecipeErrorCode,
    RecipeEvaluator,
)
from tests.widgets.compiler.utils import RENDERED, draft
from tests.widgets.recipe.utils import recipe_of

ROWS = [{"who": "Blue Harbour", "n": 41}, {"who": "Quiet Mills", "n": 1}]
CALL = {"since": "2026-12-01", "to": ["2026-12-31"], "month": 12}
DATA = {"rows": ROWS, "total": 42, "none": [], "note": "Nothing is late"}
TOTAL = "$sum([calls.c1.n])"
ROWS_EXPR = "[calls.c1.{'who': who, 'n': n}]"


class _Trials(DraftTrials):
    """One compile's trials over nine calls, each of which answered `ROWS`."""

    def __init__(self, evaluator: RecipeEvaluator | None = None, **options: Any) -> None:
        calls = [
            RecipeCall(id=f"c{n}", tool="list", side="server", arguments=CALL) for n in range(1, 10)
        ]
        evidence = Evidence(
            ask="",
            rendered_at=options.pop("rendered_at", RENDERED),
            calls=tuple(calls),
            results=options.pop("results", {call.id: ROWS for call in calls}),
            strings=options.pop("strings", telling_strings(ROWS)),
            figures=options.pop("figures", telling_figures(ROWS)),
        )
        super().__init__(
            evaluator or RecipeEvaluator(),
            evidence,
            options.pop("data", DATA),
            **{
                "blank": recipe_of({}, []),
                "deadline": float("inf"),
                "allowed": 3,
                "call_limit": 8,
                **options,
            },
        )
        self.step = 0

    async def told(self, *arguments: Any, **options: Any) -> str:
        """What the model hears about its next draft, or nothing where the run ends."""
        self.step += 1
        usage = RunUsage(requests=self.step)
        ctx = RunContext(deps=None, model=TestModel(), usage=usage, run_step=self.step)
        written = TypeAdapter(RecipeDraft).validate_python(draft(*arguments, **options))
        try:
            await self.try_recipe(ctx, written)
        except ModelRetry as retry:
            return retry.message
        return ""


@pytest.mark.parametrize(
    ("pointer", "fault"),
    [
        ("/absent", "/absent: nothing is at '/absent'."),
        ("total", "total: 'total' is not a JSON pointer."),
        ("", ": the empty pointer names the whole document."),
        ("/rows/0", "/rows/0: pointer ['rows', '0'] repeats or is inside ['rows']."),
    ],
)
async def test_a_pointer_the_recipe_cannot_hold_costs_its_own_path_alone(
    pointer: str, fault: str
) -> None:
    trials = _Trials()

    assert fault in await trials.told({"/rows": ROWS_EXPR, pointer: TOTAL})
    assert list(trials.best.paths) == ["/rows"]


@pytest.mark.parametrize(
    ("key", "pointer"),
    [
        ("Blue Harbour", "/by/Blue Harbour"),
        ("Dropped Co", "/by/Dropped Co"),
        ("A/B Ltd", "/by/A~1B Ltd"),
        ("Owed by Blue Harbour", "/by/Owed by Blue Harbour"),
    ],
)
async def test_a_key_that_is_a_value_of_the_chat_is_data_so_no_pointer_names_it(
    key: str, pointer: str
) -> None:
    data = {"by": {key: 42, "n1": 2}, "total": 42}
    strings = telling_strings(ROWS) | {"Dropped Co", "A/B Ltd"}
    trials = _Trials(data=data, strings=strings)

    told = await trials.told(
        {pointer: "$sum([calls.c1.n])", "/by/n1": "$count(calls.c1)", "/total": TOTAL}
    )

    assert f"{pointer}: its key {key!r} holds a value of the chat, so bind the object" in told
    assert list(trials.best.paths) == ["/by/n1", "/total"]


async def test_a_field_name_is_no_value_of_the_chat_though_a_row_holds_the_same_text() -> None:
    strings = telling_strings(ROWS) | {"open", "start_hour"}
    trials = _Trials(data={"open": 42, "row": {"start_hour": 42}}, strings=strings)

    assert await trials.told({"/open": TOTAL, "/row": "{'start_hour': $sum([calls.c1.n])}"}) == ""
    assert list(trials.best.paths) == ["/open", "/row"]


async def test_a_path_reads_only_calls_the_model_was_shown() -> None:
    trials = _Trials()

    told = await trials.told({"/total": TOTAL}, calls=["c1", "delete_everything"])
    assert "/total: there are no calls ['delete_everything']." in told
    assert (trials.best.calls, trials.best.paths) == ([], {})


@pytest.mark.parametrize(("calls", "expr"), [([], "$count(calls) * 0 + 42"), (["c1"], "42")])
async def test_a_path_that_reads_no_call_is_refused(calls: list[str], expr: str) -> None:
    trials = _Trials()

    told = await trials.told({"/total": expr}, calls=calls)

    assert "/total: it reads no call, so a refresh could not change it." in told
    assert trials.best.paths == {}


WRITES_OUT = "it writes out values of the chat instead of computing them"
BLUE_ROWS = [{"name": "Blue Harbour", "n": 41}, {"name": "Quiet Mills", "n": 1}]
BY_HAND = (
    "[{'name': 'Blue Harbour', 'n': $sum([calls.c1[who = 'Blue Harbour'].n])}, "
    "{'name': 'Quiet Mills', 'n': $sum([calls.c1[who = 'Quiet Mills'].n])}]"
)


@pytest.mark.parametrize(
    ("data", "expr"),
    [
        ([{"name": "Blue Harbour", "n": 41}, {"name": "Quiet Mills", "n": 1}], BY_HAND),
        (46, "($c := calls.c1; 40 + 6)"),
        (3, "($c := calls.c1; 3)"),
        (42.0, "($c := calls; 42)"),
        ({"limit": 5, "n": 42}, "{'limit': 5, 'n': $sum([calls.c1.n])}"),
        ("Blue Harbour", "($c := calls.c1; 'Blue ' & 'Harbour')"),
        ("Blue Harbour", "$exists(calls.c1) ? 'Blue ' & 'Harbour' : ''"),
        ({"Quiet Mills": 42}, "{'Quiet Mills': $sum([calls.c1.n])}"),
        ("Dropped Co", "($c := calls; 'Dropped Co')"),
        ("Blue Harbour: 42", "'Blue Harbour: ' & $sum([calls.c1.n])"),
        ("BLUE HARBOUR 42", "$uppercase('Blue Harbour') & ' ' & $sum([calls.c1.n])"),
        ("41 are late", "($c := calls; '41 are late')"),
        ("Owed: 1,250.5", "($c := calls; 'Owed: 1,250.5')"),
        (
            [{"who": "Blue Harbour", "n": 41}, {"who": "Quiet Mills", "n": 1}],
            "calls ? [{'who': 'Blue Harbour', 'n': 41}, {'who': 'Quiet Mills', 'n': 1}] : []",
        ),
    ],
)
async def test_a_path_that_writes_a_value_of_the_chat_out_is_refused(data: Any, expr: str) -> None:
    strings = telling_strings(ROWS) | {"Dropped Co"}
    data = {"p": data, "total": 42, "none": []}
    trials = _Trials(data=data, strings=strings, figures=frozenset({41, 1250.5}))

    told = await trials.told({"/p": expr, "/total": "$sum([calls.c1.n])", "/none": "[calls.x]"})

    assert f"/p: {WRITES_OUT}: " in told
    assert f"/total: {WRITES_OUT}" not in told
    assert list(trials.best.paths) == ["/total", "/none"]


async def test_the_fault_names_what_the_path_wrote_out() -> None:
    trials = _Trials(data={"p": 46})

    told = await trials.told({"/p": "($c := calls.c1; 40 + 6)"})

    assert f"/p: {WRITES_OUT}: 46." in told


@pytest.mark.parametrize(
    ("data", "expr"),
    [
        ("Nothing is late", "$count(calls.c1[n > 50]) = 0 ? 'Nothing is late' : 'Some are late'"),
        (8, "$count(calls.c1[n > 40]) = 0 ? 7 : 8"),
        (
            {"total": 42, "late": 0},
            "{'total': $sum([calls.c1.n]), 'late': $count(calls.c1[n > 99])}",
        ),
        ({"ok": True, "n": 42}, "{'ok': $count(calls.c1) >= 0, 'n': $sum([calls.c1.n])}"),
        (46, "$count(calls.c1) > 0 ? 46 : 0"),
        ("Blue Harbours: 42", "'Blue Harbours: ' & $sum([calls.c1.n])"),
        ("Top 5: 42", "'Top 5: ' & $sum([calls.c1.n])"),
    ],
)
async def test_a_constant_the_calls_chose_or_one_the_chat_does_not_hold_is_no_copy(
    data: Any, expr: str
) -> None:
    trials = _Trials(data={"p": data})

    assert await trials.told({"/p": expr}) == ""
    assert list(trials.best.paths) == ["/p"]


async def test_a_label_may_use_the_word_that_is_a_rows_state() -> None:
    trials = _Trials(data={"p": "42 open tickets"}, strings=telling_strings(ROWS) | {"open"})

    assert await trials.told({"/p": "$sum([calls.c1.n]) & ' open tickets'"}) == ""
    assert list(trials.best.paths) == ["/p"]


async def test_a_count_of_one_row_is_no_copy_though_null_counts_one_too() -> None:
    trials = _Trials(data={"p": 1}, results={"c1": ROWS[:1]})

    assert await trials.told({"/p": "$count([calls.c1])"}) == ""
    assert list(trials.best.paths) == ["/p"]


async def test_results_with_no_rows_to_empty_are_not_a_second_input() -> None:
    trials = _Trials(data={"total": 42}, results={"c1": {"total": 42}})

    assert await trials.told({"/total": "calls.c1.total"}) == ""
    assert list(trials.best.paths) == ["/total"]


async def test_results_that_hold_no_list_are_judged_on_null_alone() -> None:
    trials = _Trials(data={"p": 46}, results={"c1": {"total": 42}})

    told = await trials.told({"/p": "($c := calls.c1; 40 + 6)"})

    assert f"/p: {WRITES_OUT}: 46." in told


BESIDE = {"c1": 12, "c2": {"who": "Blue Harbour", "ok": True, "no": None, "rows": ROWS}}
LEFT = "(calls.c1 - $count(calls.c2.rows))"


@pytest.mark.parametrize(
    ("data", "expr"),
    [
        (
            "2 of 12, 10 left",
            f"$count(calls.c2.rows) & ' of ' & calls.c1 & ', ' & {LEFT} & ' left'",
        ),
        ({"who": "Blue Harbour", "left": 10}, f"{{'who': calls.c2.who, 'left': {LEFT}}}"),
    ],
)
async def test_what_a_result_says_beside_its_rows_is_read_not_written(data: Any, expr: str) -> None:
    trials = _Trials(data={"p": data}, results=BESIDE, figures=frozenset({12}))

    assert await trials.told({"/p": expr}, calls=["c1", "c2"]) == ""
    assert list(trials.best.paths) == ["/p"]


async def test_a_copy_is_found_though_the_path_fails_on_null() -> None:
    trials = _Trials(data={"p": "Blue Harbour: 10"}, results=BESIDE)

    told = await trials.told({"/p": f"'Blue Harbour: ' & {LEFT}"}, calls=["c1", "c2"])
    assert f"/p: {WRITES_OUT}: " in told


async def test_an_answer_that_is_none_does_not_count_among_the_constants() -> None:
    trials = _Trials(data={"p": 46})

    told = await trials.told({"/p": "$type(calls.c1) = 'array' ? 46 : calls.c1.nothing"})

    assert f"/p: {WRITES_OUT}: 46." in told


async def test_the_fault_lists_three_of_the_values_written_out_at_most() -> None:
    trials = _Trials(data={"p": [11, 12, 13, 14]})

    told = await trials.told({"/p": "($c := calls; [11, 12, 13, 14])"})

    assert f"/p: {WRITES_OUT}: 11, 12, 13." in told


async def test_a_number_is_a_copy_only_where_the_saved_value_holds_it() -> None:
    trials = _Trials(data={"p": 8, "q": 7})

    told = await trials.told(
        {"/p": "$count(calls.c1[n > 40]) = 0 ? 7 : 8", "/q": "($c := calls; 7)"}
    )

    assert f"/q: {WRITES_OUT}: 7." in told
    assert list(trials.best.paths) == ["/p"]


async def test_a_draft_reads_eight_calls_at_most() -> None:
    trials, eight = _Trials(), [f"c{number}" for number in range(1, 9)]
    ninth = ("$sum([calls.c9.n])", ["c9"])

    told = await trials.told({"/rows": (ROWS_EXPR, eight), "/total": ninth})

    assert "/total: the draft reads over 8 calls with it" in told
    assert [call.id for call in trials.best.calls] == eight


@pytest.mark.parametrize(
    ("lift", "fault"),
    [
        (("c0", "/since", "from"), "Argument '/since' of 'c0': there is no such call."),
        (("c1", "/since", "to"), "Argument '/since' of 'c1': there is no parameter 'to'."),
        (("c1", "/until", "from"), "Argument '/until' of 'c1': nothing is at '/until'."),
        (
            ("c1", "/to/0", "from"),
            "Argument '/to/0' of 'c1' is '2026-12-31', but 'from' was '2026-12-01' then.",
        ),
        (("c1", "/month", "from"), "Argument '/month' of 'c1' is 12, but 'from' was"),
    ],
)
async def test_an_argument_is_lifted_only_where_the_parameter_gave_it(
    lift: tuple[str, str, str], fault: str
) -> None:
    trials = _Trials()
    parameters = {"from": {"kind": "month_start"}}

    told = await trials.told(
        {"/total": TOTAL}, parameters=parameters, arguments=[lift, ("c1", "/since", "from")]
    )

    assert fault in told
    [call] = trials.best.calls
    assert (call.arguments, call.argument_parameters) == (CALL, {"/since": "from"})


async def test_only_the_calls_and_parameters_a_proven_path_needs_are_kept() -> None:
    trials = _Trials()

    await trials.told(
        {
            "/total": TOTAL,
            "/note": ("$params.late & calls.c2[0].who", ["c2"]),
            "/none": "[calls.c1[$params.day = '']]",
        },
        calls=["c1"],
        parameters={
            "from": {"kind": "month_start"},
            "late": {"kind": "now"},
            "day": {"kind": "days_ago", "n": 2},
            "spare": {"kind": "today"},
        },
        arguments=[("c1", "/since", "from"), ("c2", "/since", "from")],
    )

    assert [call.id for call in trials.best.calls] == ["c1"]
    assert list(trials.best.parameters) == ["from", "day"]


async def test_two_parameters_of_one_name_are_a_fault() -> None:
    written = draft({"/total": TOTAL}, parameters={"day": {"kind": "today"}})
    written["parameters"] *= 2
    ctx = RunContext(deps=None, model=TestModel(), usage=RunUsage(requests=1), run_step=1)

    with pytest.raises(ModelRetry, match="Two parameters are named 'day'"):
        await _Trials().try_recipe(ctx, TypeAdapter(RecipeDraft).validate_python(written))


@pytest.mark.parametrize(
    "written",
    [
        draft({f"/{number}": "calls" for number in range(33)}),
        draft({"/a": ""}),
        draft({"/a": "x" * 4097}),
        draft({}, parameters={"a b": {"kind": "today"}}),
        draft({}, parameters={"a": {"kind": "days_ago"}}),
        draft({}, parameters={"a": {"kind": "last_year"}}),
    ],
)
def test_a_draft_over_the_recipes_own_limits_is_malformed(written: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        TypeAdapter(RecipeDraft).validate_python(written)


async def test_the_differences_name_their_place_and_are_cut_short() -> None:
    data = {
        "rows": [{"a": 1, "b": [1, 2]}, {"a": 2, "b": [1]}],
        "long": ["x" * 500],
        "many": list(range(50)),
        "bare": [{"a": 1}],
    }
    trials = _Trials(data=data)

    told = await trials.told(
        {
            "/rows": "($c := calls; [{'a': 1, 'c': 0, 'b': [1, 3]}])",
            "/long": "($c := calls; ['y'])",
            "/many": "($c := calls; [[1..50]][0])",
            "/bare": "($c := calls; {'a': 1})",
        }
    )

    lines = dict(line.split(": ", 1) for line in told.splitlines() if line.startswith("/"))
    assert lines["/rows"] == "it has 1 items, not 2; /0/c is not in the data; /0/b/1 is 3, not 2"
    assert lines["/long"] == f'/0 is "y", not "{"x" * 119}...'
    assert lines["/many"].count(";") == 4
    assert lines["/bare"] == 'it is {"a": 1}, not [{"a": 1}]'


async def test_a_missing_key_is_named() -> None:
    told = await _Trials(data={"row": {"a": 1, "b": 2}}).told({"/row": "{'a': $count(calls)}"})

    assert "/row: /b is missing" in told


async def test_a_message_is_bounded_whatever_the_data_holds() -> None:
    data = {f"{number}-{'k' * 600}": "v" * 600 for number in range(32)}
    trials = _Trials(data=data)

    told = await trials.told({f"/{key}": "'n' & $count(calls)" for key in data})

    assert "and 17 more" in told
    assert len(told) < 6_200


async def test_the_list_of_proven_paths_is_bounded_too() -> None:
    data = {f"{number}-{'k' * 600}": "Blue Harbour" for number in range(31)}
    trials = _Trials(data=data)

    guarded = "$count(calls.c1) = 0 ? null : calls.c1[0].who"
    told = await trials.told({**{f"/{key}": guarded for key in data}, "/no": "calls"})
    assert len(trials.best.paths) == 31
    assert len(told) < 6_200


LATE = "$count(calls.c1[n > 50]) = 0 ? 'Nothing is late' : 'Some are late'"
FIRST = "[calls.c1[0].{'who': who, 'n': n}]"
USE = "($c := calls.c1; $params.d)"
EARLIER = "An earlier draft proved more"


async def test_a_path_proven_in_any_draft_stays_bound_when_a_later_one_breaks_it() -> None:
    trials = _Trials()

    await trials.told({"/total": TOTAL})
    told = await trials.told({"/rows": ROWS_EXPR, "/none": "[calls.c1.x]", "/total": "calls"})

    assert "/total: it " in told and EARLIER not in told
    assert sorted(trials.best.paths) == ["/none", "/rows", "/total"]
    assert [call.id for call in trials.best.calls] == ["c1"]


async def test_a_draft_that_sends_less_keeps_what_an_earlier_one_proved() -> None:
    trials = _Trials()

    await trials.told({"/rows": ROWS_EXPR, "/absent": "calls"})
    told = await trials.told({"/total": TOTAL})

    assert told == ""
    assert sorted(trials.best.paths) == ["/rows", "/total"]
    assert trials.status is CompileStatus.COMPLETE


async def test_where_paths_overlap_the_draft_covering_more_values_keeps_its_own() -> None:
    trials = _Trials()

    await trials.told({"/rows": ROWS_EXPR, "/absent": "calls"})
    await trials.told({"/rows/0": FIRST, "/total": TOTAL})
    assert sorted(trials.best.paths) == ["/rows", "/total"]

    trials = _Trials()
    await trials.told({"/rows/0": FIRST, "/absent": "calls"})
    await trials.told({"/rows": ROWS_EXPR})
    assert list(trials.best.paths) == ["/rows"]


async def test_the_same_pointer_proven_twice_is_this_drafts_on_a_tie() -> None:
    trials = _Trials()
    again = "[calls.c2.{'who': who, 'n': n}]"

    await trials.told({"/rows": ROWS_EXPR, "/absent": "calls"})
    assert await trials.told({"/rows": again}, calls=["c2"]) == ""

    assert trials.best.paths["/rows"].expr == again
    assert [call.id for call in trials.best.calls] == ["c2"]


async def test_a_path_whose_parameter_clashes_with_a_kept_one_is_left_out() -> None:
    trials = _Trials(data={"day": "2026-12-10", "stamp": "2026-12-10T12:00:00+00:00"})

    await trials.told({"/day": USE, "/absent": "calls"}, parameters={"d": {"kind": "today"}})
    assert await trials.told({"/stamp": USE}, parameters={"d": {"kind": "now"}}) == ""

    assert list(trials.best.paths) == ["/stamp"]
    assert {name: str(one.kind) for name, one in trials.best.parameters.items()} == {"d": "now"}


async def test_paths_that_share_a_parameter_of_one_definition_are_kept_together() -> None:
    trials = _Trials(data={"day": "2026-12-10", "also": "2026-12-10"})
    today = {"d": {"kind": "today"}}

    await trials.told({"/day": USE, "/absent": "calls"}, parameters=today)
    assert await trials.told({"/also": USE}, parameters=today) == ""

    assert sorted(trials.best.paths) == ["/also", "/day"]
    assert list(trials.best.parameters) == ["d"]


async def test_a_path_that_needs_no_parameter_is_kept_beside_one_that_clashes() -> None:
    trials = _Trials(data={**DATA, "day": "2026-12-10", "stamp": "2026-12-10T12:00:00+00:00"})
    rows = {"/rows": ROWS_EXPR, "/day": USE, "/absent": "calls"}

    await trials.told(rows, parameters={"d": {"kind": "today"}})
    await trials.told({"/stamp": USE, "/total": TOTAL}, parameters={"d": {"kind": "now"}})

    assert sorted(trials.best.paths) == ["/day", "/rows", "/total"]
    assert {name: str(one.kind) for name, one in trials.best.parameters.items()} == {"d": "today"}


async def test_the_parameters_an_added_path_needs_come_with_it() -> None:
    trials = _Trials(data={**DATA, "day": "2026-12-10"})
    parameters = {"d": {"kind": "today"}, "from": {"kind": "month_start"}}

    await trials.told({"/rows": ROWS_EXPR, "/absent": "calls"})
    await trials.told({"/day": USE, "/note": LATE}, parameters=parameters)
    assert sorted(trials.best.parameters) == ["d"]

    await trials.told(
        {"/total": TOTAL}, parameters=parameters, arguments=[("c1", "/since", "from")]
    )
    assert sorted(trials.best.parameters) == ["d", "from"]
    assert trials.best.calls[0].argument_parameters == {"/since": "from"}


async def test_the_calls_of_a_merged_recipe_keep_the_order_of_the_chat() -> None:
    trials = _Trials()

    await trials.told(
        {"/rows": "[calls.c2.{'who': who, 'n': n}]", "/absent": "calls"}, calls=["c2"]
    )
    await trials.told({"/total": TOTAL})

    assert [call.id for call in trials.best.calls] == ["c1", "c2"]


async def test_a_parameter_no_kept_path_needs_is_dropped() -> None:
    trials = _Trials(data={"day": "2026-12-10", "total": 42})

    await trials.told({"/day": USE, "/absent": "calls"}, parameters={"d": {"kind": "today"}})
    await trials.told({"/total": TOTAL, "/none": "calls"}, parameters={"e": {"kind": "now"}})

    assert sorted(trials.best.paths) == ["/day", "/total"]
    assert list(trials.best.parameters) == ["d"]


async def test_the_lifts_of_a_call_two_drafts_read_are_united() -> None:
    trials = _Trials()
    both = [("c1", "/since", "from")]
    parameters = {"from": {"kind": "month_start"}, "to": {"kind": "month_end"}}

    await trials.told({"/total": TOTAL}, parameters=parameters, arguments=both)
    await trials.told(
        {"/note": LATE}, parameters=parameters, arguments=[*both, ("c1", "/to/0", "to")]
    )

    [call] = trials.best.calls
    assert call.argument_parameters == {"/since": "from", "/to/0": "to"}
    assert sorted(trials.best.paths) == ["/note", "/total"]
    assert sorted(trials.best.parameters) == ["from", "to"]


async def test_a_path_whose_lift_of_an_argument_names_another_parameter_is_left_out() -> None:
    trials = _Trials()

    await trials.told(
        {"/total": TOTAL},
        parameters={"a": {"kind": "month_start"}},
        arguments=[("c1", "/since", "a")],
    )
    await trials.told(
        {"/note": LATE},
        parameters={"b": {"kind": "month_start"}},
        arguments=[("c1", "/since", "b")],
    )

    [call] = trials.best.calls
    assert list(trials.best.paths) == ["/note"]
    assert (call.argument_parameters, list(trials.best.parameters)) == ({"/since": "b"}, ["b"])


@pytest.mark.parametrize(
    ("limit", "last", "bound"), [(8, 8, True), (8, 9, False), (9, 9, True), (7, 8, False)]
)
async def test_a_path_that_would_take_the_calls_over_the_limit_is_left_out(
    limit: int, last: int, bound: bool
) -> None:
    trials = _Trials(call_limit=limit)
    read = [f"c{number}" for number in range(5, last + 1)]
    rows = (ROWS_EXPR, ["c1", "c2", "c3", "c4", "c5"])

    await trials.told({"/rows": rows, "/absent": ("calls", ["c1"])})
    await trials.told(
        {"/total": ("$sum([calls.c5.n])", read), "/note": (LATE.replace("c1", "c2"), ["c2"])}
    )

    assert ("/total" in trials.best.paths) is bound
    assert "/note" in trials.best.paths
    assert [call.id for call in trials.best.calls] == [f"c{n}" for n in range(1, last + 1)][
        : len(trials.best.calls)
    ]
    assert len(trials.best.calls) == (last if bound else 5)


async def test_a_merge_stops_at_thirty_two_paths() -> None:
    data = {f"k{number:02}": "Blue Harbour" for number in range(36)}
    guarded = "$count(calls.c1) = 0 ? null : calls.c1[0].who"
    trials = _Trials(data=data)

    first = {f"/k{number:02}": guarded for number in range(31)}
    assert await trials.told(first) == ""
    assert await trials.told({f"/k{number:02}": guarded for number in range(31, 35)}) == ""

    assert list(trials.best.paths) == [*first, "/k31"]


async def test_the_last_draft_ends_the_run_though_it_fails() -> None:
    trials = _Trials(allowed=2)

    assert await trials.told({"/total": "$count(calls)"}) != ""
    assert await trials.told({"/total": "$count(calls)"}) == ""
    assert trials.status is CompileStatus.DRAFTS_SPENT


async def test_a_draft_of_no_paths_says_that_nothing_can_be_computed() -> None:
    trials = _Trials()

    assert await trials.told({}) == ""
    assert (trials.status, trials.best.paths) == (CompileStatus.COMPLETE, {})


async def test_without_a_date_the_clock_is_the_instant_and_parameters_are_refused() -> None:
    trials = _Trials(rendered_at=None, data={"year": str(datetime.datetime.now(datetime.UTC).year)})
    year = "($c := calls; $substring($now(), 0, 4))"

    told = await trials.told({"/year": year}, parameters={"day": {"kind": "today"}})

    assert "The chat has no date, so use no parameter" in told
    assert (list(trials.best.paths), trials.best.parameters) == (["/year"], {})


class _Scripted(RecipeEvaluator):
    """Answers what is saved where a call has rows, else null; each run takes a second."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, fails_on_run: int = 0) -> None:
        super().__init__()
        self.ran: list[list[str]] = []
        self.at: set[datetime.datetime] = set()
        self.read: set[str] = set()
        self._fails_on_run = fails_on_run
        monkeypatch.setattr(time, "monotonic", lambda: float(len(self.ran)))

    def evaluate(
        self, recipe: Recipe, results: Mapping[str, Any], *, at: datetime.datetime
    ) -> dict[str, PathOutcome]:
        self.ran.append(list(recipe.paths))
        self.at.add(at)
        self.read |= results.keys()
        real = any(results.values())
        outcomes = {p: PathOutcome(value=DATA[p[1:]] if real else None) for p in recipe.paths}
        for number, (pointer, path) in enumerate(recipe.paths.items()):
            if "killer" in path.expr:
                ended = RecipeError(RecipeErrorCode.OUT_OF_MEMORY, "memory ran out")
                behind = RecipeError(RecipeErrorCode.NOT_RUN, "a path before it ended the child")
                after = list(recipe.paths)[number + 1 :]
                outcomes |= {pointer: PathOutcome(error=ended)}
                outcomes |= dict.fromkeys(after, PathOutcome(error=behind))
                break
        if len(self.ran) == self._fails_on_run:
            gone = RecipeError(RecipeErrorCode.UNAVAILABLE, "no child was free in time")
            return dict.fromkeys(recipe.paths, PathOutcome(error=gone))
        return outcomes


async def test_a_path_behind_one_that_ends_the_child_is_still_tried(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    evaluator = _Scripted(monkeypatch)
    trials = _Trials(evaluator)

    told = await trials.told({"/rows": "calls.killer", "/total": "calls", "/none": "calls"})

    assert evaluator.ran[:2] == [["/rows", "/total", "/none"], ["/total", "/none"]]
    assert "/rows: no answer: memory ran out" in told
    assert list(trials.best.paths) == ["/total", "/none"]


async def test_the_probe_gets_only_the_time_that_is_left(monkeypatch: pytest.MonkeyPatch) -> None:
    evaluator = _Scripted(monkeypatch)
    trials = _Trials(evaluator, deadline=5.0)

    told = await trials.told({"/total": "calls"})

    assert len(evaluator.ran) == 5
    assert "/total: With row 2 alone it gives no answer: the deadline passed" in told
    assert (trials.best.paths, evaluator.at, evaluator.read) == ({}, {RENDERED}, {"c1"})


@pytest.mark.parametrize("run", [1, 2, 3, 4])
async def test_no_child_for_the_try_or_for_the_probe_ends_the_run(
    monkeypatch: pytest.MonkeyPatch, run: int
) -> None:
    trials = _Trials(_Scripted(monkeypatch, fails_on_run=run))

    assert await trials.told({"/total": "calls"}) == ""
    assert (trials.status, trials.best.paths) == (CompileStatus.UNAVAILABLE, {})
