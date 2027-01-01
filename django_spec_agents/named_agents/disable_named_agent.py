from __future__ import annotations

from django.db import transaction
from django.http import HttpRequest

from django_spec_agents.named_agents.types.named_agent_policy import NamedAgentT
from django_spec_agents.named_agents.utils import (
    lock_agent,
    record_write,
    require_write,
    write_policy,
)
from django_spec_agents.utils import write_database


def disable_named_agent(request: HttpRequest, agent: NamedAgentT) -> NamedAgentT:
    """Turn `agent`'s row off, whatever its texts hold; one already off is left alone."""
    policy, using = write_policy(type(agent)), write_database(agent)
    with transaction.atomic(using=using):
        stored = lock_agent(agent, using)
        require_write(policy, request, stored)
        if not stored.enabled:
            return stored
        stored.enabled = False
        require_write(policy, request, stored)
        stored.save(using=using, update_fields=["enabled"])
        record_write(policy, request, stored, "disabled", using)
    return stored
