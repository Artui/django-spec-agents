from __future__ import annotations

import datetime
from typing import Any

import pytest

from django_spec_agents.widgets.recipe import (
    PathOutcome,
    RecipeBounds,
    evaluate_recipe,
    parse_recipe,
    resolve_arguments,
    resolve_parameters,
)

KINDS = ("today", "now", "week_start", "week_end", "month_start", "month_end")
# 23:30 UTC on the last of November is already December in Budapest, and still November in UTC.
AT = datetime.datetime(2026, 11, 30, 23, 30, tzinfo=datetime.UTC)


def _recipe(paths: dict[str, Any] | None = None, timezone: str = "Europe/Budapest") -> Any:
    return parse_recipe(
        {
            "format": "widget-recipe",
            "version": 1,
            "language": "jsonata-2/profile-1",
            "timezone": timezone,
            "parameters": {kind: {"kind": kind} for kind in KINDS}
            | {"since": {"kind": "days_ago", "n": 2}},
            "calls": [
                {
                    "id": call,
                    "tool": "list_rows",
                    "side": "server",
                    "arguments": {"days": ["", {"since": "", "kept": "2026-01-01"}]},
                    "argumentParameters": {"/days/0": "today", "/days/1/since": "since"},
                }
                for call in ("rows", "page")
            ],
            "paths": paths or {},
        }
    )


@pytest.mark.parametrize(
    ("timezone", "expected"),
    [
        (
            "Europe/Budapest",
            {
                "today": "2026-12-01",
                "now": "2026-12-01T00:30:00+01:00",
                "week_start": "2026-11-30",
                "week_end": "2026-12-06",
                "month_start": "2026-12-01",
                "month_end": "2026-12-31",
                "since": "2026-11-29",
            },
        ),
        (
            "UTC",
            {
                "today": "2026-11-30",
                "now": "2026-11-30T23:30:00+00:00",
                "week_start": "2026-11-30",
                "week_end": "2026-12-06",
                "month_start": "2026-11-01",
                "month_end": "2026-11-30",
                "since": "2026-11-28",
            },
        ),
    ],
)
def test_parameters_are_dated_in_the_recipes_timezone(
    timezone: str, expected: dict[str, str]
) -> None:
    assert resolve_parameters(_recipe(timezone=timezone), at=AT) == expected


def test_an_instant_without_a_timezone_is_refused() -> None:
    with pytest.raises(ValueError, match="aware"):
        resolve_parameters(_recipe(), at=AT.replace(tzinfo=None))


def test_arguments_take_their_parameters_and_the_recipe_keeps_its_own() -> None:
    recipe = _recipe()

    arguments = resolve_arguments(recipe, at=AT)

    assert arguments["rows"] == {
        "days": ["2026-12-01", {"since": "2026-11-29", "kept": "2026-01-01"}]
    }
    assert recipe.calls[0].arguments["days"][0] == ""


def test_each_path_reads_its_own_calls_and_fails_alone() -> None:
    recipe = _recipe(
        {
            "/ids": {"calls": ["rows"], "expr": "[calls.rows.id]"},
            "/other": {"calls": ["rows"], "expr": "calls.page.number"},
            "/page": {"calls": ["page"], "expr": "calls.page.number"},
            "/today": {"calls": [], "expr": "$params.today"},
        }
    )

    outcomes = evaluate_recipe(recipe, {"rows": [{"id": 1}]}, at=AT)

    assert outcomes["/ids"] == PathOutcome(value=[1])
    assert outcomes["/today"] == PathOutcome(value="2026-12-01")
    errors = {pointer: outcome.error for pointer, outcome in outcomes.items() if outcome.error}
    assert {pointer: error.code.value for pointer, error in errors.items()} == {
        "/other": "no_value",
        "/page": "missing_result",
    }


@pytest.mark.parametrize(
    ("result", "code"),
    [
        ("x" * 100, "results_too_large"),
        (float("nan"), "not_data"),
        (object(), "not_data"),
    ],
)
def test_results_that_are_not_bounded_json_fail_every_path(result: Any, code: str) -> None:
    recipe = _recipe({"/page": {"calls": ["page"], "expr": "calls.page"}})

    outcomes = evaluate_recipe(
        recipe, {"page": result}, at=AT, bounds=RecipeBounds(results_bytes=100)
    )

    assert [outcome.error and outcome.error.code for outcome in outcomes.values()] == [code]


def test_an_answer_shares_nothing_with_the_result_it_came_from() -> None:
    recipe = _recipe({"/rows": {"calls": ["rows"], "expr": "calls.rows"}})
    results = {"rows": [{"id": 1}]}

    outcomes = evaluate_recipe(recipe, results, at=AT)
    outcomes["/rows"].value[0]["id"] = 2

    assert results == {"rows": [{"id": 1}]}
