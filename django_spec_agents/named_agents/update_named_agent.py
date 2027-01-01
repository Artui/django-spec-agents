from __future__ import annotations

from django.db import transaction
from django.http import HttpRequest

from django_spec_agents.named_agents.types.named_agent_draft import NamedAgentDraft
from django_spec_agents.named_agents.types.named_agent_policy import NamedAgentT
from django_spec_agents.named_agents.utils import (
    DRAFTED,
    apply_draft,
    drafted_fields,
    lock_agent,
    record_write,
    require_unflagged,
    require_valid,
    require_write,
    write_policy,
)
from django_spec_agents.utils import write_database


def update_named_agent(
    request: HttpRequest, agent: NamedAgentT, draft: NamedAgentDraft
) -> NamedAgentT:
    """Replace the texts on `agent`'s row, read again under a lock; nothing else is written."""
    policy, using = write_policy(type(agent)), write_database(agent)
    with transaction.atomic(using=using):
        stored = lock_agent(agent, using)
        require_write(policy, request, stored)
        apply_draft(stored, draft)
        require_valid(stored, *DRAFTED)
        require_unflagged(stored)
        require_write(policy, request, stored)
        stored.save(using=using, update_fields=[*drafted_fields(stored), "updated_at"])
        record_write(policy, request, stored, "updated", using)
    return stored
