from __future__ import annotations

import datetime
import json
import pathlib
from typing import Any

from django_spec_agents.widgets.recipe import Recipe, parse_recipe

FIXTURES = pathlib.Path(__file__).resolve().parents[2] / "fixtures" / "recipe"
AT = datetime.datetime(2026, 12, 10, 12, tzinfo=datetime.UTC)


def load(name: str) -> dict[str, Any]:
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


def recipe_of(
    exprs: dict[str, str],
    calls: list[str] | None = None,
    parameters: dict[str, Any] | None = None,
) -> Recipe:
    """A recipe whose every path reads every one of `calls`."""
    calls = ["e"] if calls is None else calls
    return parse_recipe(
        {
            "format": "widget-recipe",
            "version": 1,
            "language": "jsonata-2",
            "timezone": "UTC",
            "parameters": parameters or {},
            "calls": [{"id": call, "tool": call, "side": "server"} for call in calls],
            "paths": {path: {"calls": calls, "expr": expr} for path, expr in exprs.items()},
        }
    )
