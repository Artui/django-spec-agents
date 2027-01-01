from __future__ import annotations

from dataclasses import dataclass

from django_spec_agents.child_sessions.types.shown_agent import ShownAgent
from django_spec_agents.policy.charter.types.agent_charter import AgentCharter


@dataclass
class ShownCharter(AgentCharter):
    """The charter of a stored chain's run whose agent has a name, which its reports then say."""

    shown: ShownAgent | None = None


__all__ = ["ShownCharter"]
