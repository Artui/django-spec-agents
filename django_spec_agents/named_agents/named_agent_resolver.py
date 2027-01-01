from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from django_spec_agents.named_agents.abstract_named_agent import AbstractNamedAgent
from django_spec_agents.named_agents.resolve_named_agent import resolve_named_agent
from django_spec_agents.named_agents.utils import charter_of, refuse_old_name, written_agents
from django_spec_agents.policy.charter.types.agent_charter import AgentCharter


@dataclass(frozen=True)
class NamedAgentResolver:
    """The kernel's resolver of `model`'s agents, which also answers what bounds one."""

    model: type[AbstractNamedAgent]

    def __call__(self, handle: str) -> Any:
        return resolve_named_agent(self.model, handle)

    def charter(self, handle: str) -> AgentCharter:
        return charter_of(self.model, handle)

    def steward_id(self, handle: str) -> str | None:
        """The id of whoever answers for the agent, `None` with no agent or no steward."""
        refuse_old_name(self, "sponsor_id", "steward_id")
        agent = written_agents(self.model).filter(handle=handle).first()
        return None if agent is None or agent.steward is None else str(agent.steward.pk)
