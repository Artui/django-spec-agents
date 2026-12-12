from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass, field

from jsonata import Jsonata

from django_spec_agents.widgets.recipe.types.profile_issue import ProfileIssue


@dataclass(frozen=True)
class CheckedExpression:
    """A parsed expression; no list may come out of `single_steps`."""

    issues: list[ProfileIssue]
    jsonata: Jsonata | None = None
    single_steps: Collection[int] = field(default_factory=frozenset)
