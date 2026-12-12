from __future__ import annotations

from typing import Any

from pydantic import TypeAdapter

from django_spec_agents.widgets.recipe.types.recipe import Recipe


def dump_recipe(recipe: Recipe) -> dict[str, Any]:
    """The recipe as the JSON document to store, which `parse_recipe` reads back."""
    return TypeAdapter(Recipe).dump_python(recipe, mode="json", by_alias=True, exclude_none=False)
