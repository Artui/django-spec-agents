from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping
from typing import Any

# The array indexes `apply_path_outcomes` reads: no sign, no leading zero, ASCII digits alone.
_INDEX = re.compile(r"0|[1-9][0-9]{0,9}")


def pointer_tokens(pointer: str) -> tuple[str, ...]:
    """An RFC 6901 pointer's tokens, unescaped; `/` is the root too, as A2UI renderers read it."""
    if pointer == "/":
        return ()
    if pointer and not pointer.startswith("/"):
        raise ValueError(f"{pointer!r} is not a JSON pointer")
    return tuple(token.replace("~1", "/").replace("~0", "~") for token in pointer.split("/")[1:])


def check_disjoint(pointers: Iterable[str]) -> None:
    """Refuse a pointer that repeats or is inside another, which sorting puts right before it."""
    tokens = sorted(map(pointer_tokens, pointers))
    for outer, inner in zip(tokens, tokens[1:], strict=False):
        if inner[: len(outer)] == outer:
            raise ValueError(f"pointer {list(inner)} repeats or is inside {list(outer)}")


def find_pointer(document: Any, pointer: str) -> tuple[Any, str | int]:
    """The container holding the value at `pointer`, and its key there."""
    container, key, value = None, "", document
    for token in pointer_tokens(pointer):
        container = value
        if isinstance(container, dict) and token in container:
            key = token
        elif (
            isinstance(container, list) and _INDEX.fullmatch(token) and int(token) < len(container)
        ):
            key = int(token)
        else:
            raise ValueError(f"nothing is at {pointer!r}")
        value = container[key]
    if container is None:
        raise ValueError("the empty pointer names the whole document")
    return container, key


def change_lists(value: Any, change: Callable[[list[Any]], list[Any]]) -> Any:
    """`value` with each outermost list replaced by `change` of it."""
    if isinstance(value, list):
        return change(value)
    if isinstance(value, dict):
        return {key: change_lists(item, change) for key, item in value.items()}
    return value


def emptied_results(results: Mapping[str, Any]) -> dict[str, Any]:
    """The results with every outermost list emptied."""
    return {call: change_lists(result, lambda rows: []) for call, result in results.items()}
