from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from django_spec_agents.widgets.recipe.types.recipe_error import RecipeError


@dataclass(frozen=True, kw_only=True)
class PathOutcome:
    """One path's refresh: `value`, which may be `None`, or the `error` that stopped it."""

    value: Any = None
    error: RecipeError | None = None
