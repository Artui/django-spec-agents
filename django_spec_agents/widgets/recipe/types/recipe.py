from __future__ import annotations

from dataclasses import field
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from pydantic import Field, model_validator
from pydantic.dataclasses import dataclass

from django_spec_agents.widgets.recipe.types.max_call_limit import MAX_CALL_LIMIT
from django_spec_agents.widgets.recipe.types.most_paths import MOST_PATHS
from django_spec_agents.widgets.recipe.types.recipe_call import RecipeCall
from django_spec_agents.widgets.recipe.types.recipe_config import RECIPE_CONFIG
from django_spec_agents.widgets.recipe.types.recipe_parameter import RecipeParameter
from django_spec_agents.widgets.recipe.types.recipe_path import RecipePath
from django_spec_agents.widgets.recipe.utils import check_disjoint, find_pointer

_NAME = Field(pattern=r"^[A-Za-z][A-Za-z0-9_]{0,63}$")


@dataclass(frozen=True, kw_only=True, config=RECIPE_CONFIG)
class Recipe:
    """How a saved widget's data is refreshed: the calls to replay and a transform per path.

    `paths` maps a JSON pointer into the widget's data to the transform that fills it, and
    `frozen` lists the pointers that keep their saved value. No pointer is inside another.
    """

    format: Literal["widget-recipe"]
    version: Literal[1]
    language: Literal["jsonata-2"]
    timezone: str
    parameters: dict[Annotated[str, _NAME], RecipeParameter] = field(default_factory=dict)
    calls: Annotated[list[RecipeCall], Field(max_length=MAX_CALL_LIMIT)]
    paths: Annotated[dict[str, RecipePath], Field(max_length=MOST_PATHS)]
    frozen: list[str] = field(default_factory=list)

    @model_validator(mode="after")
    def _names_resolve(self) -> Recipe:
        try:
            ZoneInfo(self.timezone)
        except (KeyError, OSError, ValueError):
            raise ValueError(f"unknown timezone {self.timezone!r}") from None
        ids = [call.id for call in self.calls]
        if len(set(ids)) != len(ids):
            raise ValueError("two calls share an id")
        for pointer, path in self.paths.items():
            if unknown := sorted(set(path.calls) - set(ids)):
                raise ValueError(f"path {pointer!r} reads unknown calls {unknown}")
        for call in self.calls:
            for pointer, name in call.argument_parameters.items():
                if name not in self.parameters:
                    raise ValueError(f"call {call.id!r} names unknown parameter {name!r}")
                find_pointer(call.arguments, pointer)
            check_disjoint(call.argument_parameters)
        check_disjoint([*self.paths, *self.frozen])
        return self
