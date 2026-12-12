from __future__ import annotations

from typing import Annotated

from pydantic import Field, model_validator
from pydantic.dataclasses import dataclass

from django_spec_agents.widgets.recipe.types.parameter_kind import ParameterKind
from django_spec_agents.widgets.recipe.types.recipe_config import RECIPE_CONFIG


@dataclass(frozen=True, kw_only=True, config=RECIPE_CONFIG)
class RecipeParameter:
    """A value computed at each refresh; `n` is the number of days, for `days_ago` alone."""

    kind: ParameterKind
    n: Annotated[int, Field(ge=0, le=3660)] | None = None

    @model_validator(mode="after")
    def _n_goes_with_days_ago(self) -> RecipeParameter:
        if (self.n is not None) is not (self.kind is ParameterKind.DAYS_AGO):
            raise ValueError("n is required by days_ago and refused by every other kind")
        return self
