from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from django_spec_agents.widgets.actions.utils import surface_components


def surface_actions(operations: Iterable[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """The actions a surface's components send to the server, by name.

    Each name has one `context` template for each component that sends it, `{}` for one with
    none. An action the browser runs itself, a `functionCall`, is not listed.
    """
    found: dict[str, list[dict[str, Any]]] = {}
    pending: list[Any] = list(reversed(surface_components(operations)))
    while pending:
        item = pending.pop()
        if isinstance(item, list):
            pending.extend(reversed(item))
        elif isinstance(item, dict):
            event = item.get("event")
            if isinstance(event, dict) and isinstance(event.get("name"), str):
                context = event.get("context")
                found.setdefault(event["name"], []).append(
                    context if isinstance(context, dict) else {}
                )
            else:
                pending.extend(reversed(item.values()))
    return found


__all__ = ["surface_actions"]
