from __future__ import annotations

import datetime
import math
import time
from collections import defaultdict
from collections.abc import Mapping
from typing import Any

import pytest

from django_spec_agents.widgets.recipe import (
    PathOutcome,
    Recipe,
    RecipeError,
    RecipeErrorCode,
    RecipeEvaluator,
    ShapeIssue,
    probe_shape,
)
from tests.widgets.recipe.utils import AT, load, recipe_of

HAZARDS = load("hazards")
WIDGETS = load("widgets")
ROWS = HAZARDS["results"]


def _probe(expr: str, results: dict[str, Any] = ROWS) -> ShapeIssue | None:
    """The one path's issue, with what it answers now as the saved value."""
    recipe = recipe_of({"/path": expr}, sorted(results))
    now = RecipeEvaluator().evaluate(recipe, results, at=AT)["/path"]
    assert now.error is None
    saved = {"/path": now.value}
    return probe_shape(RecipeEvaluator(), recipe, results, saved, at=AT).get("/path")


@pytest.mark.parametrize("case", [pytest.param(c, id=c["name"]) for c in HAZARDS["cases"]])
def test_a_hazard_is_caught_or_is_one_of_the_two_known_misses(case: dict[str, Any]) -> None:
    assert (_probe(case["expr"]) is not None) is case["caught"]


def test_the_hazards_are_the_ones_measured() -> None:
    assert [case["caught"] for case in HAZARDS["cases"]].count(True) == 16
    assert [case["caught"] for case in HAZARDS["cases"]].count(False) == 2


def test_no_measured_recipe_is_refused() -> None:
    at = datetime.datetime.fromisoformat(WIDGETS["at"])
    by_calls = defaultdict(list)
    for case in WIDGETS["cases"]:
        by_calls[tuple(case["calls"])].append(case)
    issues, probed = {}, 0
    for calls, cases in by_calls.items():
        recipe = recipe_of(
            {f"/{case['path']}": case["expr"] for case in cases}, list(calls), WIDGETS["parameters"]
        )
        saved = {f"/{case['path']}": case["expected"]["many"] for case in cases}
        issues |= probe_shape(RecipeEvaluator(), recipe, WIDGETS["inputs"]["many"], saved, at=at)
        probed += len(saved)

    assert issues == {}
    assert probed == 28


def test_an_issue_names_the_rows_it_was_found_on() -> None:
    lost = _probe("calls.e.items[id = 1].title")
    bare = _probe("[calls.e.items.[id, title]]")

    assert lost is not None and bare is not None
    assert lost.variant == "no rows"
    assert lost.message.startswith("With no rows it gives no answer: ")
    assert bare.variant == "row 1 alone"
    assert bare.message == "With row 1 alone its lists, objects or keys differ: [1, 'a']"


def test_no_answer_passes_on_doubled_rows_alone() -> None:
    unique = "$count(calls.e) = 0 ? '' : $count(calls.e[id = 1]) > 1 ? missing : 'x'"
    results = {"e": [{"id": 1}, {"id": 2}]}

    assert _probe(unique, results) is None
    assert _probe("$count(calls.e) > 2 ? {} : 'x'", results) is not None


def test_a_row_past_the_eighth_is_not_tried() -> None:
    rows = {"e": list(range(1, 11))}

    assert _probe("calls.e = [9] ? [] : 'x'", rows) is None
    assert _probe("calls.e = [8] ? [] : 'x'", rows) is not None


def test_a_shorter_list_keeps_a_row_beside_a_longer_one() -> None:
    results = {"e": [1, 2, 3], "one": [1]}

    assert _probe("$count(calls.e) = 1 and $count(calls.one) = 0 ? [] : 'x'", results) is None


def test_null_fits_any_shape_and_any_shape_fits_null() -> None:
    assert _probe("$count(calls.e.items) = 0 ? null : {'a': 1}") is None
    assert _probe("$count(calls.e.items) = 3 ? null : {'a': 1}") is None


@pytest.mark.parametrize("expr", ["{}", "[]", "'x'"])
@pytest.mark.parametrize("now", ["{'a': 1}", "[1]", "1"])
def test_an_object_a_list_and_a_plain_value_are_three_shapes(now: str, expr: str) -> None:
    same = {"{'a': 1}": "{}", "[1]": "[]", "1": "'x'"}[now] == expr and expr != "{}"

    assert (_probe(f"$count(calls.e.items) = 0 ? {expr} : {now}") is None) is same


def test_each_path_is_judged_alone() -> None:
    recipe = recipe_of({"/bad": "calls.e.items[id = 1].title", "/good": "$count(calls.e.items)"})

    issues = probe_shape(RecipeEvaluator(), recipe, ROWS, {"/bad": "a", "/good": 3}, at=AT)

    assert list(issues) == ["/bad"]


def _endless_at(rows: int) -> str:
    return f"( $f := function($n){{ $f($n + 1) }}; $count(calls.e) = {rows} ? $f(0) : 1 )"


def test_a_path_that_ends_the_child_is_the_only_one_blamed() -> None:
    recipe = recipe_of({"/bad": _endless_at(0), "/good": "$count(calls.e)"})
    # A busy machine takes over 5 s to give the child its 2 s of CPU.
    evaluator = RecipeEvaluator(timeout=30)

    issues = probe_shape(evaluator, recipe, {"e": [1]}, {"/bad": 1, "/good": 1}, at=AT)

    assert list(issues) == ["/bad"]
    assert "the CPU limit" in issues["/bad"].message


def test_a_path_behind_one_that_ends_the_child_is_still_judged() -> None:
    recipe = recipe_of({"/bad": _endless_at(2), "/lost": "$count(calls.e) = 2 ? {} : 1"})

    issues = probe_shape(RecipeEvaluator(), recipe, {"e": [1]}, {"/bad": 1, "/lost": 1}, at=AT)

    assert {path: issue.variant for path, issue in issues.items()} == {"/lost": "rows doubled"}


def test_any_rows_fit_where_none_were_saved() -> None:
    assert _probe("$count(calls.e.items) = 3 ? [] : [{'a': 1}]") is None


def test_a_probe_with_no_child_raises_rather_than_blaming_the_recipe() -> None:
    evaluator = RecipeEvaluator(interpreter="/nowhere/python")

    with pytest.raises(RecipeError) as caught:
        probe_shape(evaluator, recipe_of({"/n": "1"}), ROWS, {"/n": 1}, at=AT)

    assert caught.value.code == "unavailable"


class _Clocked(RecipeEvaluator):
    """Answers null everywhere and moves the clock one second a run."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, ends_child: str | None = None) -> None:
        super().__init__()
        self.now = 0.0
        self._ends_child = ends_child
        monkeypatch.setattr(time, "monotonic", lambda: self.now)

    def evaluate(
        self, recipe: Recipe, results: Mapping[str, Any], *, at: datetime.datetime
    ) -> dict[str, PathOutcome]:
        self.now += 1
        outcomes = {pointer: PathOutcome() for pointer in recipe.paths}
        if self._ends_child in outcomes:
            behind = list(outcomes)[list(outcomes).index(self._ends_child) + 1 :]
            error = RecipeError(RecipeErrorCode.NOT_RUN, "a path before it ended the child")
            outcomes |= dict.fromkeys(behind, PathOutcome(error=error))
        return outcomes


def _probe_until(evaluator: _Clocked, deadline: float | None) -> list[tuple[str, str]]:
    """Two paths over two rows, which is four variants: each issue's pointer and variant."""
    recipe, saved = recipe_of({"/a": "1", "/b": "2"}), {"/a": None, "/b": None}
    issues = probe_shape(evaluator, recipe, {"e": [1, 2]}, saved, at=AT, deadline=deadline)
    for issue in issues.values():
        assert issue.outcome.error is not None
        assert issue.outcome.error.code is RecipeErrorCode.TIMEOUT
        assert "the deadline passed before it was checked" in issue.message
    return [(pointer, issue.variant) for pointer, issue in issues.items()]


@pytest.mark.parametrize(
    ("deadline", "variant"),
    [(0.0, "no rows"), (1.0, "row 1 alone"), (1.5, "row 2 alone"), (3.0, "rows doubled")],
)
def test_every_path_undecided_at_the_deadline_is_an_issue(
    monkeypatch: pytest.MonkeyPatch, deadline: float, variant: str
) -> None:
    evaluator = _Clocked(monkeypatch)

    assert _probe_until(evaluator, deadline) == [("/a", variant), ("/b", variant)]
    assert evaluator.now == math.ceil(deadline)


def test_a_run_that_starts_before_the_deadline_still_decides(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert _probe_until(_Clocked(monkeypatch), 3.5) == []


def test_a_path_behind_one_that_ended_the_child_is_undecided_at_the_deadline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert _probe_until(_Clocked(monkeypatch, "/a"), 7.0) == [("/b", "rows doubled")]
    assert _probe_until(_Clocked(monkeypatch, "/a"), 7.5) == []


def test_a_probe_with_no_deadline_runs_to_its_end(monkeypatch: pytest.MonkeyPatch) -> None:
    evaluator = _Clocked(monkeypatch)
    evaluator.now = 1e9

    assert _probe_until(evaluator, None) == []
    assert evaluator.now == 1e9 + 4
