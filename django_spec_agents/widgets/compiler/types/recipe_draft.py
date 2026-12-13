from __future__ import annotations

from dataclasses import field
from typing import Annotated

from pydantic import Field
from pydantic.dataclasses import dataclass

from django_spec_agents.widgets.recipe.types.most_paths import MOST_PATHS
from django_spec_agents.widgets.recipe.types.recipe_parameter import RecipeParameter


@dataclass(frozen=True, kw_only=True)
class _Path:
    pointer: Annotated[str, Field(description="A JSON Pointer into the widget's data.")]
    calls: Annotated[list[str], Field(description="The ids of the calls the expression reads.")]
    expr: Annotated[str, Field(min_length=1, max_length=4096, description="JSONata 2.")]


@dataclass(frozen=True, kw_only=True)
class _Parameter:
    name: Annotated[str, Field(pattern=r"^[A-Za-z][A-Za-z0-9_]{0,63}$")]
    value: RecipeParameter


@dataclass(frozen=True, kw_only=True)
class _Argument:
    call: Annotated[str, Field(description="A call's id.")]
    argument: Annotated[str, Field(description="A JSON Pointer into that call's arguments.")]
    parameter: Annotated[str, Field(description="The name of a parameter of this draft.")]


@dataclass(frozen=True, kw_only=True)
class RecipeDraft:
    """What the model writes: never a tool's name or arguments, only the ids of calls it saw."""

    paths: Annotated[list[_Path], Field(max_length=MOST_PATHS)]
    parameters: list[_Parameter] = field(default_factory=list)
    arguments: Annotated[
        list[_Argument], Field(description="Arguments a parameter replaces at each refresh.")
    ] = field(default_factory=list)
