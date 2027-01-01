from __future__ import annotations

from typing import Generic, Literal, Protocol, runtime_checkable

from django.http import HttpRequest

from django_spec_agents.named_agents.types.named_agent_policy import NamedAgentT


@runtime_checkable
class NamedAgentRecording(Protocol, Generic[NamedAgentT]):
    """The optional hook a [`NamedAgentPolicy`][django_spec_agents.named_agents.NamedAgentPolicy]
    adds to record who changed an agent."""

    def after_write(
        self,
        request: HttpRequest,
        agent: NamedAgentT,
        change: Literal["created", "updated", "limited", "enabled", "disabled"],
    ) -> None:
        """Called once a write is committed, which stands whatever this does."""
        ...


__all__ = ["NamedAgentRecording"]
