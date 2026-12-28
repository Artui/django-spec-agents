from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from itertools import count
from typing import Any

from django_spec_agents.policy.audit.types.call_clearance import CallClearance
from django_spec_agents.types.agent_principal_kind import AGENT_PRINCIPAL_KIND
from django_spec_agents.types.user_principal_kind import USER_PRINCIPAL_KIND
from django_spec_agents.utils import is_impersonation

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


def impersonated_subject(deps: Any) -> tuple[str, str] | None:
    """The person a run impersonates as a ``(kind, identifier)`` text pair, else ``None``."""
    principal: Any = getattr(deps, "principal", None)
    if not is_impersonation(principal):
        return None
    return USER_PRINCIPAL_KIND, _guarded(lambda: _identifier(principal.subject))


def acting_user_id(deps: Any) -> str | None:
    """The run's user as `user_id` names them, whatever its deps are."""
    return _guarded(lambda: user_id(getattr(deps, "user", None)))


def user_id(user: Any) -> str | None:
    """The primary key as text, ``None`` where there is none, a marker where reading it raises."""
    return _guarded(lambda: None if (key := getattr(user, "pk", None)) is None else str(key))


def clearance(*, approved: bool, connector_id: str | None) -> CallClearance:
    """What let a call run. A connector's runs without an approval only when always allowed."""
    if approved:
        return CallClearance.APPROVED
    return CallClearance.NOT_NEEDED if connector_id is None else CallClearance.ALWAYS_ALLOWED


def _identifier(person: Any) -> str:
    """The primary key as text, or the person's own text where there is none."""
    key = getattr(person, "pk", None)
    return str(person if key is None else key)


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
