from __future__ import annotations

from typing import Annotated

from pydantic import Field
from pydantic.dataclasses import dataclass

from django_spec_agents.widgets.recipe.types.recipe_config import RECIPE_CONFIG


@dataclass(frozen=True, kw_only=True, config=RECIPE_CONFIG)
class RecipePath:
    """One data path's transform: the calls it reads, by id, and a profile 1 expression."""

    calls: list[str]
    expr: Annotated[str, Field(min_length=1, max_length=4096)]
