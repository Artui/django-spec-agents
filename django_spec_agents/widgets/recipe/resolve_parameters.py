from __future__ import annotations

import calendar
import datetime
from zoneinfo import ZoneInfo

from django_spec_agents.widgets.recipe.types.parameter_kind import ParameterKind
from django_spec_agents.widgets.recipe.types.recipe import Recipe
from django_spec_agents.widgets.recipe.types.recipe_parameter import RecipeParameter


def resolve_parameters(recipe: Recipe, *, at: datetime.datetime) -> dict[str, str]:
    """Each parameter's value at the instant ``at``, in the recipe's timezone.

    ``at`` must be aware: the clock at a refresh, the render call's own time at a save.
    """
    if at.tzinfo is None:
        raise ValueError("at must be an aware datetime")
    local = at.astimezone(ZoneInfo(recipe.timezone))
    return {name: _value(parameter, local) for name, parameter in recipe.parameters.items()}


def _value(parameter: RecipeParameter, local: datetime.datetime) -> str:
    if parameter.kind is ParameterKind.NOW:
        return local.isoformat(timespec="seconds")
    today = local.date()
    last = calendar.monthrange(today.year, today.month)[1]
    monday = today - datetime.timedelta(days=today.weekday())
    return {
        ParameterKind.TODAY: today,
        ParameterKind.WEEK_START: monday,
        ParameterKind.WEEK_END: monday + datetime.timedelta(days=6),
        ParameterKind.MONTH_START: today.replace(day=1),
        ParameterKind.MONTH_END: today.replace(day=last),
        ParameterKind.DAYS_AGO: today - datetime.timedelta(days=parameter.n or 0),
    }[parameter.kind].isoformat()
