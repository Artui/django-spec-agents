from __future__ import annotations

import re
from collections.abc import Collection, Iterable, Iterator
from typing import Any, cast

from jsonata import Jsonata, Parser

# The parser's own tree, whose fields each construct fills differently.
Node = Any

_QUOTED = r"""'(?:\\.|[^'\\])*'|"(?:\\.|[^"\\])*"|`[^`]*`|/\*.*?\*/"""
_TOKENS = re.compile(rf"{_QUOTED}|\?\?|\?:|[()\[\]{{}}]", re.DOTALL)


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
    """The container holding the value at ``pointer``, and its key there."""
    container, key, value = None, "", document
    for token in pointer_tokens(pointer):
        container = value
        if isinstance(container, dict) and token in container:
            key = token
        elif isinstance(container, list) and token.isdecimal() and int(token) < len(container):
            key = int(token)
        else:
            raise ValueError(f"nothing is at {pointer!r}")
        value = container[key]
    if container is None:
        raise ValueError("the empty pointer names the whole document")
    return container, key


def alternatives_depth(expr: str) -> int:
    """How many `??` deep the left sides nest; the parser reads a left side twice for each."""
    levels = [(0, 0)]
    for token in _TOKENS.findall(expr):
        alternative, closed = levels[-1]
        if token in ("??", "?:"):
            levels[-1] = (max(alternative, closed + 1), closed)
        elif token in "([{":
            levels.append((0, 0))
        elif token in ")]}" and len(levels) > 1:
            levels.pop()
            outer, beside = levels[-1]
            levels[-1] = (outer, max(beside, alternative, closed))
    return max(map(max, levels))


class TooComplexError(Exception):
    """Raised when reading an expression takes more steps than any honest one needs."""


def _marker(kind: str) -> Node:
    marker: Any = Parser.Symbol(cast(Any, None))
    marker.type = kind
    return marker


# What a name holds that no node of the tree gives: one row of a list, or anything.
ITEM = _marker("item")
ANYTHING = _marker("anything")


def children_of(node: Node) -> Iterator[Node]:
    """Every node a node holds, whatever the field, so none is hidden from the checks."""
    stack = [value for key, value in vars(node).items() if key != "_outer_instance"]
    while stack:
        value = stack.pop()
        if isinstance(value, Parser.Symbol):
            yield value
        elif isinstance(value, (list, tuple)):
            stack.extend(value)


def nodes_of(tree: Node) -> Iterator[Node]:
    """Every node of a tree, once."""
    seen: set[int] = set()
    stack = [tree]
    while stack:
        node = stack.pop()
        if id(node) not in seen:
            seen.add(id(node))
            yield node
            stack.extend(children_of(node))


def stages_of(step: Node) -> list[Node]:
    """The filters and positions on a step."""
    return [*(step.predicate or ()), *(step.stages or ())]


def steps_of(node: Node) -> list[Node]:
    """A path's steps; any other node may carry filters as a path of one step does."""
    return node.steps if node.type == "path" else [node]


def pairs_of(node: Node) -> list[Any]:
    """The key and value pairs of an object or of a group."""
    return node.lhs_object or []


def is_array(node: Node) -> bool:
    """Whether a node is written `[ ... ]`."""
    return node.type == "unary" and node.value == "["


def bare(node: Node) -> Node:
    """A node out of the brackets that hold it alone."""
    while (
        node.type == "block" and len(node.expressions) == 1 and not (stages_of(node) or node.group)
    ):
        node = node.expressions[0]
    return node


def bound_names(node: Node) -> list[str]:
    """The names a node binds, for the nodes after or inside it."""
    names = [node.focus, node.index]
    if node.type == "bind":
        names.append(node.lhs.value)
    elif node.type == "index":
        # A position after a filter is a stage of its own.
        names.append(node.value)
    elif node.type == "lambda":
        names.extend(argument.value for argument in node.arguments)
    return [name for name in names if name is not None]


def built_ins() -> Collection[str]:
    """The names the library binds."""
    frame: Any = Jsonata.static_frame
    return frame.bindings
