from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from pydantic import TypeAdapter, ValidationError

from django_spec_agents.widgets.recipe.types.recipe import Recipe
from django_spec_agents.widgets.recipe.types.recipe_error import RecipeError
from django_spec_agents.widgets.recipe.types.recipe_error_code import RecipeErrorCode

_HEADER = {"format": "widget-recipe", "version": 1, "language": "jsonata-2/profile-1"}


def parse_recipe(data: Mapping[str, Any]) -> Recipe:
    """Read a stored recipe, raising `RecipeError`.

    Its code is `unsupported` for another format, version or language, which a re-save
    recompiles, and `invalid` for a recipe that breaks this one's rules.
    """
    header = {key: data.get(key) for key in _HEADER}
    if header != _HEADER or isinstance(header["version"], bool):
        raise RecipeError(RecipeErrorCode.UNSUPPORTED, f"cannot evaluate {header}")
    try:
        return TypeAdapter(Recipe).validate_python(dict(data))
    except ValidationError as error:
        raise RecipeError(RecipeErrorCode.INVALID, str(error)) from error
