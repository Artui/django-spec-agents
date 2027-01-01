from __future__ import annotations

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import HttpRequest

from django_spec_agents.named_agents.types.named_agent_policy import NamedAgentT
from django_spec_agents.named_agents.utils import (
    lock_agent,
    record_write,
    require_steward,
    require_write,
    steward_answers,
    write_policy,
)
from django_spec_agents.utils import write_database


def enable_named_agent(
    request: HttpRequest, agent: NamedAgentT, *, answer_for_it: bool = False
) -> NamedAgentT:
    """Turn `agent`'s row on; `answer_for_it` makes the caller steward where nobody valid is."""
    policy, using = write_policy(type(agent)), write_database(agent)
    with transaction.atomic(using=using):
        stored = lock_agent(agent, using)
        require_write(policy, request, stored)
        written = ["enabled"]
        if answer_for_it and not steward_answers(stored):
            user = getattr(request, "user", None)
            if not getattr(user, "is_authenticated", False):
                raise PermissionDenied("Only a signed-in user answers for an agent.")
            stored.steward = user
            written.append("steward")
        elif stored.enabled:
            require_steward(stored)
            return stored
        stored.enabled = True
        require_write(policy, request, stored)
        require_steward(stored)
        stored.save(using=using, update_fields=written)
        record_write(policy, request, stored, "enabled", using)
    return stored
