from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import replace

from django_spec_agents.widgets.recipe.types.most_calls import MOST_CALLS
from django_spec_agents.widgets.recipe.types.most_paths import MOST_PATHS
from django_spec_agents.widgets.recipe.types.recipe import Recipe
from django_spec_agents.widgets.recipe.types.recipe_call import RecipeCall
from django_spec_agents.widgets.recipe.utils import check_disjoint


def merge_recipes(kept: Recipe, other: Recipe, order: Sequence[str]) -> Recipe:
    """`kept` with each path of `other` that fits beside it: no overlap, limit or clash."""
    paths, parameters = dict(kept.paths), dict(kept.parameters)
    calls = {call.id: call for call in kept.calls}
    for pointer, path in other.paths.items():
        theirs = [call for call in other.calls if call.id in path.calls]
        united = [_united(calls.get(call.id), call) for call in theirs]
        lifted = {name for call in theirs for name in call.argument_parameters.values()}
        needed = {
            name: one
            for name, one in other.parameters.items()
            if name in lifted or name in path.expr
        }
        if (
            len(paths) >= MOST_PATHS
            or len(calls.keys() | {call.id for call in theirs}) > MOST_CALLS
            or None in united
            or any(parameters.get(name, one) != one for name, one in needed.items())
            or not _disjoint(paths, pointer)
        ):
            continue
        paths[pointer] = path
        calls |= {call.id: call for call in united if call is not None}
        parameters |= needed
    ordered = sorted(calls.values(), key=lambda call: order.index(call.id))
    return replace(kept, paths=paths, calls=ordered, parameters=parameters)


def _united(held: RecipeCall | None, call: RecipeCall) -> RecipeCall | None:
    """The call with the lifts of both, or `None` where an argument has two parameters."""
    if held is None:
        return call
    lifts = held.argument_parameters
    if any(
        lifts.get(argument, name) != name for argument, name in call.argument_parameters.items()
    ):
        return None
    return replace(call, argument_parameters=lifts | call.argument_parameters)


def _disjoint(paths: Iterable[str], pointer: str) -> bool:
    try:
        check_disjoint([*paths, pointer])
    except ValueError:
        return False
    return True


__all__ = ["merge_recipes"]
