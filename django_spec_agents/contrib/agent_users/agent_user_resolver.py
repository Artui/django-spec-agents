from __future__ import annotations

from typing import Any

from django_spec_agents.contrib.agent_users.models import AgentUser


class AgentUserResolver:
    """An `AgentIdentityResolver` over `AgentUser`: a named agent acts as its profile's user."""

    def principal_for(self, agent: Any) -> Any:
        """The user of the profile under `agent.identity_key`; `DoesNotExist` when none has it."""
        return AgentUser.objects.select_related("user").get(identity_key=agent.identity_key).user
