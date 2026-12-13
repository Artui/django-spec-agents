from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from django_spec_agents.widgets.recipe.utils import check_disjoint, pointer_tokens


def uncovered_pointers(data: Any, pointers: Iterable[str]) -> list[str]:
    """Where a widget's `data` holds a value that none of `pointers` covers, sorted.

    A pointer covers the value it names and everything inside it. An empty list or object
    is a value, and so is null. Each answer is the outermost pointer with nothing covered
    under it, so `pointers` and the answers together cover every value exactly once. With
    no pointers the answer is the root, `""`. It is also the answer for a top-level key
    that is the empty string, which no other pointer names.

    Raises `ValueError` for a pointer that is malformed, repeated or inside another.
    """
    pointers = list(pointers)
    check_disjoint(pointers)
    covering = set(map(pointer_tokens, pointers))
    above = {tokens[:depth] for tokens in covering for depth in range(len(tokens))}
    uncovered: set[str] = set()
    pending: list[tuple[tuple[str, ...], Any]] = [((), data)]
    while pending:
        tokens, value = pending.pop()
        if tokens in covering:
            continue
        inside = _items(value) if tokens in above else []
        if inside:
            pending.extend(((*tokens, token), item) for token, item in inside)
        else:
            uncovered.add(_pointer(tokens))
    return sorted(uncovered)


def _items(value: Any) -> list[tuple[str, Any]]:
    if isinstance(value, dict):
        return list(value.items())
    if isinstance(value, list):
        return [(str(index), item) for index, item in enumerate(value)]
    return []


def _pointer(tokens: tuple[str, ...]) -> str:
    """The RFC 6901 text; `/` would be read as the root, so the key it names answers the root."""
    text = "".join("/" + token.replace("~", "~0").replace("/", "~1") for token in tokens)
    return "" if text == "/" else text


__all__ = ["uncovered_pointers"]
