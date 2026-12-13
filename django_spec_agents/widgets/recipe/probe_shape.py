from __future__ import annotations

import dataclasses
import datetime
import time
from collections.abc import Callable, Iterator, Mapping
from typing import Any

from django_spec_agents.widgets.recipe.recipe_evaluator import RecipeEvaluator
from django_spec_agents.widgets.recipe.types.path_outcome import PathOutcome
from django_spec_agents.widgets.recipe.types.recipe import Recipe
from django_spec_agents.widgets.recipe.types.recipe_error import RecipeError
from django_spec_agents.widgets.recipe.types.recipe_error_code import RecipeErrorCode
from django_spec_agents.widgets.recipe.types.recipe_path import RecipePath
from django_spec_agents.widgets.recipe.types.shape_issue import ShapeIssue

_MOST_ROWS = 8
_DOUBLED = "rows doubled"
_NO_TIME = "the deadline passed before it was checked"


def probe_shape(
    evaluator: RecipeEvaluator,
    recipe: Recipe,
    results: Mapping[str, Any],
    saved: Mapping[str, Any],
    *,
    at: datetime.datetime,
    deadline: float | None = None,
) -> dict[str, ShapeIssue]:
    """The paths whose answer would not keep its shape as the data changes, with one issue each.

    `saved` is what each path answers on `results`, by pointer. The recipe runs again on the
    same results with every list emptied, cut to each of its rows in turn (eight at most) and
    doubled. A path that answers nothing, or whose lists, objects or keys differ from the
    saved ones, is an issue. No answer on doubled rows is not, since doubling breaks keys that
    were unique. An answer of null always passes, as does any answer where null was saved.

    `deadline` is a `time.monotonic()` value, and no run starts after it. Every path still
    undecided then is an issue with the code `timeout`, so a path with no issue always passed
    every check. A run already started finishes, within the evaluator's own timeout.

    The recipe runs up to ten times, or more where a path ends its child, so probe outside a
    request. Raises `RecipeError` with the code `unavailable` where no child process can start.
    """
    issues: dict[str, ShapeIssue] = {}
    paths = recipe.paths
    for variant, rows in _variants(dict(results)):
        undecided = set(paths)
        for pointer, outcome in _run_all(evaluator, recipe, paths, rows, at, deadline):
            undecided.remove(pointer)
            if not _passes(variant, saved[pointer], outcome):
                issues[pointer] = ShapeIssue(variant=variant, outcome=outcome)
        late = PathOutcome(error=RecipeError(RecipeErrorCode.TIMEOUT, _NO_TIME))
        issues |= {p: ShapeIssue(variant=variant, outcome=late) for p in paths if p in undecided}
        paths = {pointer: path for pointer, path in paths.items() if pointer not in issues}
    return issues


def _run_all(
    evaluator: RecipeEvaluator,
    recipe: Recipe,
    paths: Mapping[str, RecipePath],
    results: Mapping[str, Any],
    at: datetime.datetime,
    deadline: float | None,
) -> Iterator[tuple[str, PathOutcome]]:
    """Every path's own outcome by the deadline: one behind a path that ended the child reruns."""
    while paths and (deadline is None or time.monotonic() < deadline):
        outcomes = evaluator.evaluate(dataclasses.replace(recipe, paths=paths), results, at=at)
        paths = {pointer: paths[pointer] for pointer, o in outcomes.items() if _not_run(o)}
        yield from ((pointer, o) for pointer, o in outcomes.items() if pointer not in paths)


def _not_run(outcome: PathOutcome) -> bool:
    return outcome.error is not None and outcome.error.code is RecipeErrorCode.NOT_RUN


def _passes(variant: str, saved: Any, outcome: PathOutcome) -> bool:
    if outcome.error is None:
        return _fits(saved, outcome.value)
    if outcome.error.code is RecipeErrorCode.UNAVAILABLE:
        raise outcome.error
    return variant == _DOUBLED


def _variants(results: dict[str, Any]) -> Iterator[tuple[str, dict[str, Any]]]:
    """The results with every outermost list changed alike, each with its name."""
    longest = max((len(found) for found in _lists(results)), default=0)
    yield "no rows", _changed(results, lambda rows: [])
    for number in range(min(longest, _MOST_ROWS)):
        yield f"row {number + 1} alone", _changed(results, _one_row(number))
    yield _DOUBLED, _changed(results, lambda rows: rows + rows)


def _one_row(number: int) -> Callable[[list[Any]], list[Any]]:
    """Cut a list to one row, wrapping round so that a shorter list still has one."""
    return lambda rows: [rows[number % len(rows)]] if rows else []


def _lists(value: Any) -> Iterator[list[Any]]:
    if isinstance(value, list):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _lists(item)


def _changed(value: Any, change: Callable[[list[Any]], list[Any]]) -> Any:
    if isinstance(value, list):
        return change(value)
    if isinstance(value, dict):
        return {key: _changed(item, change) for key, item in value.items()}
    return value


def _fits(saved: Any, got: Any) -> bool:
    """Whether an answer has the saved one's shape; each of its rows need fit only one saved."""
    if saved is None or got is None:
        return True
    if isinstance(saved, dict) and isinstance(got, dict):
        return saved.keys() == got.keys() and all(_fits(saved[key], got[key]) for key in saved)
    if isinstance(saved, list) and isinstance(got, list):
        return not saved or all(any(_fits(row, item) for row in saved) for item in got)
    return not isinstance(saved, (dict, list)) and not isinstance(got, (dict, list))
