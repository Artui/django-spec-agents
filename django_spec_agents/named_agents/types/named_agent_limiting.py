from __future__ import annotations

from typing import Generic, Protocol, runtime_checkable

from django.http import HttpRequest

from django_spec_agents.named_agents.types.named_agent_policy import NamedAgentT


@runtime_checkable
class NamedAgentLimiting(Protocol, Generic[NamedAgentT]):
    """The optional hook a [`NamedAgentPolicy`][django_spec_agents.named_agents.NamedAgentPolicy]
    adds to let some callers set an agent's limits. Without it, nobody does."""

    def can_set_limits(self, request: HttpRequest, agent: NamedAgentT) -> bool:
        """Whether the caller may set `agent`'s limits. Asked as well as `can_write`."""
        ...


__all__ = ["NamedAgentLimiting"]
