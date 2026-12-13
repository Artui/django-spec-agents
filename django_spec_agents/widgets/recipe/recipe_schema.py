from __future__ import annotations

from typing import Any

from pydantic import TypeAdapter

from django_spec_agents.widgets.recipe.types.recipe import Recipe


def recipe_schema() -> dict[str, Any]:
    """The `widget-recipe` version 1 JSON Schema, what `parse_recipe` takes."""
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        **TypeAdapter(Recipe).json_schema(),
    }
