from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from django_spec_agents.widgets.recipe.check_expression import check_expression
from django_spec_agents.widgets.recipe.run_expression import run_expression
from django_spec_agents.widgets.recipe.types.recipe_bounds import RecipeBounds
from django_spec_agents.widgets.recipe.types.recipe_error import RecipeError
from django_spec_agents.widgets.recipe.types.recipe_error_code import RecipeErrorCode


def evaluate_expression(
    expr: str,
    calls: Mapping[str, Any],
    *,
    parameters: Mapping[str, str],
    bounds: RecipeBounds,
) -> Any:
    """One profile 1 expression's value over ``calls``, raising `RecipeError`."""
    read = check_expression(expr, parameters)
    if read.issues or read.jsonata is None:
        rules = "; ".join(f"{issue.rule.value}: {issue.message}" for issue in read.issues)
        raise RecipeError(RecipeErrorCode.PROFILE, rules)
    steps = getattr(read.jsonata.ast, "steps", None) or ()
    if any(isinstance(result, str) for result in calls.values()) and not (
        len(steps) == 2 and all(step.type == "name" for step in steps)
    ):
        message = "a call answered prose, which a path may only show whole"
        raise RecipeError(RecipeErrorCode.PROSE, message)
    return run_expression(
        read.jsonata,
        {"calls": dict(calls)},
        parameters=parameters,
        bounds=bounds,
        single_steps=read.single_steps,
    )
