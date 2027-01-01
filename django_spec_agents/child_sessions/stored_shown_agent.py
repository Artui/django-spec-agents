from __future__ import annotations

from typing import Any

from django.db import router

from django_spec_agents.child_sessions.types.shown_agent import ShownAgent
from django_spec_agents.policy.charter.read_shown_name import read_shown_name


def stored_shown_agent(model: Any, handle: str | None) -> ShownAgent | None:
    """The name in the row of ``model``'s agent ``handle``: it queries, and never raises."""
    if model is None or handle is None:
        return None

    def ask() -> Any:
        written = model._default_manager.using(router.db_for_write(model))
        return written.get(handle=handle).shown_name()

    name = read_shown_name(handle, ask)
    return None if name is None else ShownAgent(handle, name)


__all__ = ["stored_shown_agent"]
