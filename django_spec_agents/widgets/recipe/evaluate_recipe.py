from __future__ import annotations

import datetime
import json
from collections.abc import Mapping
from typing import Any

from django_spec_agents.widgets.recipe.evaluate_expression import evaluate_expression
from django_spec_agents.widgets.recipe.resolve_parameters import resolve_parameters
from django_spec_agents.widgets.recipe.types.path_outcome import PathOutcome
from django_spec_agents.widgets.recipe.types.recipe import Recipe
from django_spec_agents.widgets.recipe.types.recipe_bounds import RecipeBounds
from django_spec_agents.widgets.recipe.types.recipe_error import RecipeError
from django_spec_agents.widgets.recipe.types.recipe_error_code import RecipeErrorCode


def evaluate_recipe(
    recipe: Recipe,
    results: Mapping[str, Any],
    *,
    at: datetime.datetime,
    bounds: RecipeBounds | None = None,
) -> dict[str, PathOutcome]:
    """Every path's value from the calls' ``results``, by call id, at the instant ``at``.

    A path fails alone: one whose call has no result answers `missing_result`, and the
    others still evaluate. This is CPU work, so an async caller runs it in a thread.
    """
    bounds = bounds or RecipeBounds()
    parameters = resolve_parameters(recipe, at=at)
    try:
        calls = _as_json(results, bounds)
    except RecipeError as error:
        return {pointer: PathOutcome(error=error) for pointer in recipe.paths}
    outcomes = {}
    for pointer, path in recipe.paths.items():
        try:
            if missing := sorted(set(path.calls) - calls.keys()):
                raise RecipeError(RecipeErrorCode.MISSING_RESULT, f"no result for {missing}")
            value = evaluate_expression(
                path.expr,
                {name: calls[name] for name in path.calls},
                parameters=parameters,
                bounds=bounds,
            )
            outcomes[pointer] = PathOutcome(value=value)
        except RecipeError as error:
            outcomes[pointer] = PathOutcome(error=error)
    return outcomes


def _as_json(results: Mapping[str, Any], bounds: RecipeBounds) -> dict[str, Any]:
    """The results as plain JSON values of their own, inside the size bound."""
    try:
        text = json.dumps(dict(results), allow_nan=False, ensure_ascii=False)
        size = len(text.encode())
        if size <= bounds.results_bytes:
            return json.loads(text)
    except (RecursionError, TypeError, ValueError) as error:
        raise RecipeError(RecipeErrorCode.NOT_DATA, f"a result is not JSON: {error}") from error
    raise RecipeError(RecipeErrorCode.RESULTS_TOO_LARGE, f"the results are {size} bytes")
