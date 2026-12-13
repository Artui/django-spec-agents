from __future__ import annotations

from dataclasses import replace
from typing import Any

from django_spec_agents.widgets.compiler.types.evidence import Evidence
from django_spec_agents.widgets.compiler.types.recipe_draft import RecipeDraft
from django_spec_agents.widgets.compiler.utils import holds_text, is_field_name, narrow_recipe
from django_spec_agents.widgets.recipe.resolve_parameters import resolve_parameters
from django_spec_agents.widgets.recipe.types.most_calls import MOST_CALLS
from django_spec_agents.widgets.recipe.types.recipe import Recipe
from django_spec_agents.widgets.recipe.types.recipe_parameter import RecipeParameter
from django_spec_agents.widgets.recipe.types.recipe_path import RecipePath
from django_spec_agents.widgets.recipe.utils import check_disjoint, find_pointer, pointer_tokens


def assemble_recipe(
    draft: RecipeDraft, blank: Recipe, evidence: Evidence, data: Any
) -> tuple[Recipe, list[str]]:
    """The draft's usable part over the chat's own calls, and one line for each fault in it."""
    faults: list[str] = []
    recipe = replace(blank, parameters=_parameters(draft, evidence, faults))
    lifted = _lifted(draft, evidence, recipe, faults)
    paths = _paths(draft, evidence, data, faults)
    read = {call for path in paths.values() for call in path.calls}
    calls = [
        replace(call, argument_parameters=lifted[call.id])
        for call in evidence.calls
        if call.id in read
    ]
    return narrow_recipe(replace(recipe, calls=calls, paths=paths), paths), faults


def _parameters(
    draft: RecipeDraft, evidence: Evidence, faults: list[str]
) -> dict[str, RecipeParameter]:
    if draft.parameters and evidence.rendered_at is None:
        faults.append("The chat has no date, so use no parameter and keep each argument as it is.")
        return {}
    parameters: dict[str, RecipeParameter] = {}
    for item in draft.parameters:
        if item.name in parameters:
            faults.append(f"Two parameters are named {item.name!r}.")
        parameters[item.name] = item.value
    return parameters


def _lifted(
    draft: RecipeDraft, evidence: Evidence, recipe: Recipe, faults: list[str]
) -> dict[str, dict[str, str]]:
    """By call, the arguments a parameter replaces: only where it gave that literal in the chat."""
    lifted: dict[str, dict[str, str]] = {call.id: {} for call in evidence.calls}
    at = evidence.rendered_at
    values = {} if at is None else resolve_parameters(recipe, at=at)
    arguments = {call.id: call.arguments for call in evidence.calls}
    for item in draft.arguments:
        where = f"Argument {item.argument!r} of {item.call!r}"
        if item.call not in arguments:
            faults.append(f"{where}: there is no such call.")
            continue
        if item.parameter not in values:
            faults.append(f"{where}: there is no parameter {item.parameter!r}.")
            continue
        try:
            container, key = find_pointer(arguments[item.call], item.argument)
        except ValueError as error:
            faults.append(f"{where}: {error}.")
            continue
        value = values[item.parameter]
        if container[key] != value:
            faults.append(
                f"{where} is {container[key]!r}, but {item.parameter!r} was {value!r} then."
            )
            continue
        lifted[item.call][item.argument] = item.parameter
    return lifted


def _paths(
    draft: RecipeDraft, evidence: Evidence, data: Any, faults: list[str]
) -> dict[str, RecipePath]:
    known = {call.id for call in evidence.calls}
    paths: dict[str, RecipePath] = {}
    read: set[str] = set()
    for item in draft.paths:
        try:
            find_pointer(data, item.pointer)
            check_disjoint([*paths, item.pointer])
        except ValueError as error:
            faults.append(f"{item.pointer}: {error}.")
            continue
        tokens = [token for token in pointer_tokens(item.pointer) if not is_field_name(token)]
        if named := [t for t in tokens if any(holds_text(t, each) for each in evidence.strings)]:
            where = f"{item.pointer}: its key {named[0]!r} holds a value of the chat"
            faults.append(f"{where}, so bind the object above it, or write rows rather than keys.")
        elif unknown := sorted(set(item.calls) - known):
            faults.append(f"{item.pointer}: there are no calls {unknown}.")
        elif not item.calls or "calls" not in item.expr:
            faults.append(f"{item.pointer}: it reads no call, so a refresh could not change it.")
        elif len(read | set(item.calls)) > MOST_CALLS:
            faults.append(f"{item.pointer}: the draft reads over {MOST_CALLS} calls with it.")
        else:
            read |= set(item.calls)
            paths[item.pointer] = RecipePath(calls=item.calls, expr=item.expr)
    return paths


__all__ = ["assemble_recipe"]
