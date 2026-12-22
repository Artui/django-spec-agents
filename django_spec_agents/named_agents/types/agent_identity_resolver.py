from __future__ import annotations

from typing import Any, Protocol


class AgentIdentityResolver(Protocol):
    """Whom a named agent acts as: the host's, so no user model is assumed."""

    def principal_for(self, agent: Any) -> Any:
        """The principal `agent.identity_key` names, which permission checks are asked about.

        Return `None`, or let a lookup's `DoesNotExist` propagate, when it names no one: the
        agent then does not act. Never answer with someone else, such as the sponsor.
        """
        ...
