from __future__ import annotations

from typing import Generic, Protocol, runtime_checkable

from django.http import HttpRequest

from django_spec_agents.named_agents.types.named_agent_policy import NamedAgentT


@runtime_checkable
class NamedAgentCreating(Protocol, Generic[NamedAgentT]):
    """The optional hook a [`NamedAgentPolicy`][django_spec_agents.named_agents.NamedAgentPolicy]
    adds to let people create agents. Without it, nobody does."""

    def new_agent(self, request: HttpRequest) -> NamedAgentT | None:
        """An unsaved agent, or `None` to refuse. A list may ask too, so it has no side effects."""
        ...


__all__ = ["NamedAgentCreating"]
