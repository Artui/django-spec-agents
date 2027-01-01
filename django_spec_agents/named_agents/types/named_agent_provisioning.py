from __future__ import annotations

from typing import Generic, Protocol, runtime_checkable

from django.http import HttpRequest

from django_spec_agents.named_agents.types.named_agent_policy import NamedAgentT


@runtime_checkable
class NamedAgentProvisioning(Protocol, Generic[NamedAgentT]):
    """The optional hook a [`NamedAgentPolicy`][django_spec_agents.named_agents.NamedAgentPolicy]
    adds to make the account a new agent acts as."""

    def provision(self, request: HttpRequest, agent: NamedAgentT) -> None:
        """Make the account and set `agent.identity_key`. If it raises, nothing is saved."""
        ...


__all__ = ["NamedAgentProvisioning"]
