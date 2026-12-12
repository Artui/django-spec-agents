from __future__ import annotations

import copy
import re
from collections.abc import Mapping
from typing import Any

from django_spec_agents.widgets.recipe.types.path_outcome import PathOutcome
from django_spec_agents.widgets.recipe.utils import pointer_tokens

_INDEX = re.compile(r"0|[1-9][0-9]{0,9}")


def apply_path_outcomes(data: Any, outcomes: Mapping[str, PathOutcome]) -> Any:
    """A copy of a widget's saved data with each path's outcome in place.

    A path with a value is filled and one with an error is emptied, so nothing the saver
    saw there reaches the viewer: an object's key goes, an array's item becomes `None`
    and the root becomes `{}`.
    """
    paths = [(pointer_tokens(pointer), outcome) for pointer, outcome in outcomes.items()]
    paths.sort(key=lambda path: len(path[0]))
    shown = copy.deepcopy(data)
    for tokens, outcome in paths:
        if outcome.error is None:
            shown = _filled(shown, tokens, copy.deepcopy(outcome.value))
    for tokens, outcome in paths:
        if outcome.error is not None:
            shown = _emptied(shown, tokens)
    return shown


def _emptied(node: Any, tokens: tuple[str, ...]) -> Any:
    """`node` less what is at `tokens`: a key goes, an array item is `None`, the root is `{}`."""
    if not tokens:
        return {}
    token, rest = tokens[0], tokens[1:]
    if isinstance(node, list) and _is_item(node, token):
        node[int(token)] = _emptied(node[int(token)], rest) if rest else None
    elif isinstance(node, dict) and token in node:
        if rest:
            node[token] = _emptied(node[token], rest)
        else:
            del node[token]
    return node


def _filled(node: Any, tokens: tuple[str, ...], value: Any) -> Any:
    """`node` with `value` at `tokens`: a missing object is made, a missing array item is not."""
    if not tokens:
        return value
    token, rest = tokens[0], tokens[1:]
    if isinstance(node, list):
        if _is_item(node, token):
            node[int(token)] = _filled(node[int(token)], rest, value)
        return node
    made = node if isinstance(node, dict) else {}
    made[token] = _filled(made.get(token), rest, value)
    return made


def _is_item(items: list[Any], token: str) -> bool:
    return _INDEX.fullmatch(token) is not None and int(token) < len(items)
