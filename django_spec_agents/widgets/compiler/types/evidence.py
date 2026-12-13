from __future__ import annotations

import datetime
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from django_spec_agents.widgets.recipe.types.recipe_call import RecipeCall


@dataclass(frozen=True, kw_only=True)
class Evidence:
    """What the chat holds for one widget: the ask, the calls a refresh may make, their results.

    `rendered_at` is `None` where the transcript has no time to trust. `strings` holds the
    telling texts among the values of every result the chat read, calls left out included."""

    ask: str
    rendered_at: datetime.datetime | None
    calls: tuple[RecipeCall, ...]
    results: Mapping[str, Any]
    strings: frozenset[str] = frozenset()
