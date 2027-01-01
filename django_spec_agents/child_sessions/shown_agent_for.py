from __future__ import annotations

from typing import Any

from asgiref.sync import sync_to_async

from django_spec_agents.child_sessions.types.shown_agent import ShownAgent
from django_spec_agents.policy.charter.read_shown_name import read_shown_name
from django_spec_agents.utils import acting_agent


async def shown_agent_for(deps: Any) -> ShownAgent | None:
    """The run's agent, by the name in its own charter; a host's charter may have none."""
    acting = acting_agent(deps) if getattr(deps, "chain", ()) else None
    if acting is None:
        return None
    (handle, principal), charter = acting, getattr(deps, "charter", None)
    name, ask = None, getattr(principal, "shown_name", None)
    if charter is not None:
        same = getattr(charter, "handle", None) == handle
        name = getattr(charter, "shown_name", None) if same else None
    elif callable(ask):
        name = await sync_to_async(read_shown_name)(handle, ask)
    return ShownAgent(handle, name) if name else None


__all__ = ["shown_agent_for"]
