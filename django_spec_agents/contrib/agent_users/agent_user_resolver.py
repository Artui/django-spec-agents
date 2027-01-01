from __future__ import annotations

from typing import Any

from django.db import router

from django_spec_agents.contrib.agent_users.models import AgentUser


class AgentUserResolver:
    """An `AgentIdentityResolver` over `AgentUser`: a named agent acts as its profile's user."""

    def principal_for(self, agent: Any) -> Any:
        """The user of the profile under `agent.identity_key`; `DoesNotExist` when none has it.

        Read where it is written: a replica would not have the account of a new agent yet.
        """
        rows = AgentUser.objects.using(router.db_for_write(AgentUser)).select_related("user")
        return rows.get(identity_key=agent.identity_key).user
