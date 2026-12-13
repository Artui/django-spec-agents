from __future__ import annotations

import re
from collections.abc import Collection, Sequence
from dataclasses import replace
from typing import Any

from django_spec_agents.widgets.recipe.types.recipe import Recipe


def telling_leaves(value: Any) -> set[str | float]:
    """The texts and numbers in a JSON value that two values seldom share by chance."""
    telling: set[str | float] = set()
    pending = [value]
    while pending:
        item = pending.pop()
        if isinstance(item, dict):
            pending.extend(item.values())
        elif isinstance(item, list):
            pending.extend(item)
        elif isinstance(item, str):
            telling |= {item} if len(item.strip()) > 2 else set()
        elif isinstance(item, (int, float)) and (abs(item) >= 10 or item % 1 != 0):
            telling.add(item)
    return telling


def telling_strings(value: Any) -> frozenset[str]:
    """The texts in a JSON value that two values seldom share by chance."""
    return frozenset(leaf for leaf in telling_leaves(value) if isinstance(leaf, str))


def telling_figures(value: Any) -> frozenset[float]:
    """The numbers in a JSON value that two values seldom share by chance."""
    return frozenset(leaf for leaf in telling_leaves(value) if not isinstance(leaf, str))


def is_field_name(key: str) -> bool:
    """Whether a key reads as a name in code, such as `open`, which results often hold as text."""
    return re.fullmatch(r"[a-z_][A-Za-z0-9_]*", key) is not None


def holds_text(text: str, value: str) -> bool:
    """Whether a text has this value in it, as whole words in any case; a field name must equal."""
    if is_field_name(value):
        return text == value
    words = re.escape(value.strip().casefold())
    return re.search(rf"(?<!\w){words}(?!\w)", text.casefold()) is not None


def narrow_recipe(recipe: Recipe, pointers: Collection[str], frozen: Sequence[str] = ()) -> Recipe:
    """The recipe with these paths alone, and only the calls and parameters they need."""
    paths = {pointer: path for pointer, path in recipe.paths.items() if pointer in pointers}
    read = {call for path in paths.values() for call in path.calls}
    calls = [call for call in recipe.calls if call.id in read]
    lifted = {name for call in calls for name in call.argument_parameters.values()}
    parameters = {
        name: parameter
        for name, parameter in recipe.parameters.items()
        if name in lifted or any(name in path.expr for path in paths.values())
    }
    return replace(recipe, paths=paths, calls=calls, parameters=parameters, frozen=list(frozen))
