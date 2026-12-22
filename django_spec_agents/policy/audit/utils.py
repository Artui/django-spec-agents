from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from itertools import count
from typing import Any

from django_spec_agents.types.agent_principal_kind import AGENT_PRINCIPAL_KIND

_CIRCULAR = "<circular>"
_TOO_DEEP = "<too deep>"
_TOO_MANY = "<too many>"
_UNPRINTABLE = "<unprintable>"
_MAX_DEPTH = 64
_MAX_VALUES = 100_000
_SCALARS = (str, int, float, bool, type(None))


def arguments_repr(arguments: Any) -> str:
    """A call's arguments as audit text: json's own for str keys, a marker where json cannot."""
    try:
        return json.dumps(arguments, default=str, sort_keys=True)
    except Exception:
        return json.dumps(_plain(arguments, (), count(1)), sort_keys=True)


def agent_chain(deps: Any) -> tuple[tuple[str, str], ...] | None:
    """The run's chain as text pairs when a named agent acts in it, else ``None``."""
    chain = getattr(deps, "chain", None) or ()
    pairs = tuple((str(kind), str(identifier)) for kind, identifier in chain)
    return pairs if pairs and pairs[0][0] == AGENT_PRINCIPAL_KIND else None


def _plain(value: Any, path: tuple[int, ...], written: Iterator[int]) -> Any:
    """Only str-keyed dicts, lists and scalars, so the one dump after it cannot fail."""
    if next(written) > _MAX_VALUES:
        return _TOO_MANY
    return _guarded(lambda: _convert(value, path, written))


def _guarded(make: Callable[[], Any]) -> Any:
    """What `make` returns, or a marker when it raises."""
    try:
        return make()
    except Exception:
        return _UNPRINTABLE


def _convert(value: Any, path: tuple[int, ...], written: Iterator[int]) -> Any:
    if isinstance(value, _SCALARS):
        json.dumps(value)  # Python refuses to write an int of over 4300 digits.
        return value
    if id(value) in path:
        return _CIRCULAR
    if len(path) >= _MAX_DEPTH:
        return _TOO_DEEP
    inner = (*path, id(value))
    if isinstance(value, dict):
        return _plain_dict(value, inner, written)
    if isinstance(value, list | tuple):
        return [_plain(item, inner, written) for item in value]
    return str(value)


def _plain_dict(
    value: dict[Any, Any], path: tuple[int, ...], written: Iterator[int]
) -> dict[str, Any]:
    """Every key as text, as json writes the ones it knows; a clash keeps both under `#n`."""
    plain: dict[str, Any] = {}
    for key, item in value.items():
        text = _guarded(lambda key=key: _key_text(key))
        unique, clashes = text, 1
        while unique in plain:
            clashes += 1
            unique = f"{text}#{clashes}"
        plain[unique] = _plain(item, path, written)
    return plain


def _key_text(key: Any) -> str:
    if isinstance(key, str):
        return key
    return json.dumps(key) if isinstance(key, _SCALARS) else str(key)
