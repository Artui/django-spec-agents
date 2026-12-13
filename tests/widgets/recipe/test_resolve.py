from __future__ import annotations

import datetime
from typing import Any

import pytest

from django_spec_agents.widgets.recipe import (
    parse_recipe,
    resolve_arguments,
    resolve_parameters,
)

KINDS = ("today", "now", "week_start", "week_end", "month_start", "month_end")
# 23:30 UTC on the last of November is already December in Budapest, and still November in UTC.
AT = datetime.datetime(2026, 11, 30, 23, 30, tzinfo=datetime.UTC)


def _recipe(timezone: str = "Europe/Budapest") -> Any:
    return parse_recipe(
        {
            "format": "widget-recipe",
            "version": 1,
            "language": "jsonata-2",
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
            "paths": {},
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
    assert resolve_parameters(_recipe(timezone), at=AT) == expected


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
