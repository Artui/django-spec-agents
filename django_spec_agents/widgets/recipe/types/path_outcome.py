from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from django_spec_agents.widgets.recipe.types.recipe_error import RecipeError
from django_spec_agents.widgets.recipe.types.recipe_error_code import RecipeErrorCode
from django_spec_agents.widgets.types.replay_result import ReplayResult
from django_spec_agents.widgets.types.replay_status import ReplayStatus


@dataclass(frozen=True, kw_only=True)
class PathOutcome:
    """One path's refresh: `value`, which may be `None`, or the `error` that stopped it."""

    value: Any = None
    error: RecipeError | None = None

    @property
    def result(self) -> ReplayResult:
        """The outcome as `apply_path_outcomes` takes it, which never says why it failed."""
        if self.error is None:
            return ReplayResult(ReplayStatus.OK, self.value)
        if self.error.code is RecipeErrorCode.UNAVAILABLE:
            return ReplayResult(ReplayStatus.UNAVAILABLE)
        return ReplayResult(ReplayStatus.FAILED)
