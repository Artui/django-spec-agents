from __future__ import annotations

from typing import Any

from asgiref.sync import sync_to_async

from django_spec_agents.child_sessions.types.shown_agent import ShownAgent
from django_spec_agents.child_sessions.types.shown_charter import ShownCharter
from django_spec_agents.child_sessions.utils import read_shown_agent
from django_spec_agents.utils import acting_agent


async def shown_agent_for(deps: Any) -> ShownAgent | None:
    """The run's agent by name: a charter holds it, since a principal is only its identity."""
    charter = getattr(deps, "charter", None)
    if charter is not None:
        return charter.shown if isinstance(charter, ShownCharter) else None
    acting = acting_agent(deps) if getattr(deps, "chain", ()) else None
    if acting is None:
        return None
    handle, principal = acting
    ask = getattr(principal, "shown_name", None)
    return await sync_to_async(read_shown_agent)(handle, ask) if callable(ask) else None


__all__ = ["shown_agent_for"]
