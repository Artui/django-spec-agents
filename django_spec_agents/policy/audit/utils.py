from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

_CIRCULAR = "<circular>"
_TOO_DEEP = "<too deep>"
_UNPRINTABLE = "<unprintable>"
_MAX_DEPTH = 64
_SCALARS = (str, int, float, bool, type(None))


def arguments_repr(arguments: Any) -> str:
    """A call's arguments as audit text: json's own for str keys, a marker where json cannot."""
    try:
        return json.dumps(arguments, default=str, sort_keys=True)
    except Exception:
        return json.dumps(_plain(arguments, ()), sort_keys=True)


def _plain(value: Any, path: tuple[int, ...]) -> Any:
    """Only str-keyed dicts, lists and scalars, so the one dump after it cannot fail."""
    return _guarded(lambda: _convert(value, path))


def _guarded(make: Callable[[], Any]) -> Any:
    """What `make` returns, or a marker when it raises."""
    try:
        return make()
    except Exception:
        return _UNPRINTABLE


def _convert(value: Any, path: tuple[int, ...]) -> Any:
    if isinstance(value, _SCALARS):
        return value
    if id(value) in path:
        return _CIRCULAR
    if len(path) >= _MAX_DEPTH:
        return _TOO_DEEP
    inner = (*path, id(value))
    if isinstance(value, dict):
        return _plain_dict(value, inner)
    if isinstance(value, list | tuple):
        return [_plain(item, inner) for item in value]
    return str(value)


def _plain_dict(value: dict[Any, Any], path: tuple[int, ...]) -> dict[str, Any]:
    """Every key as text, as json writes the ones it knows; a clash keeps both under `#n`."""
    plain: dict[str, Any] = {}
    for key, item in value.items():
        text = _guarded(lambda key=key: _key_text(key))
        unique, count = text, 1
        while unique in plain:
            count += 1
            unique = f"{text}#{count}"
        plain[unique] = _plain(item, path)
    return plain


def _key_text(key: Any) -> str:
    if isinstance(key, str):
        return key
    return json.dumps(key) if isinstance(key, _SCALARS) else str(key)
