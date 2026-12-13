from __future__ import annotations

import copy
import datetime
from typing import Any

from django_spec_agents.widgets.recipe.resolve_parameters import resolve_parameters
from django_spec_agents.widgets.recipe.types.recipe import Recipe
from django_spec_agents.widgets.recipe.utils import find_pointer


def resolve_arguments(recipe: Recipe, *, at: datetime.datetime) -> dict[str, dict[str, Any]]:
    """Each call's arguments by call id, with its parameters' values at ``at`` in place."""
    values = resolve_parameters(recipe, at=at)
    resolved = {}
    for call in recipe.calls:
        arguments = copy.deepcopy(call.arguments)
        for pointer, name in call.argument_parameters.items():
            container, key = find_pointer(arguments, pointer)
            container[key] = values[name]
        resolved[call.id] = arguments
    return resolved
