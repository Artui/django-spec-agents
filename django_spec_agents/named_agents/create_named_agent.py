from __future__ import annotations

from django.db import transaction
from django.http import HttpRequest

from django_spec_agents.named_agents.types.named_agent_draft import NamedAgentDraft
from django_spec_agents.named_agents.types.named_agent_policy import NamedAgentT
from django_spec_agents.named_agents.utils import (
    DRAFTED,
    apply_draft,
    claim_handle,
    new_agent,
    provision,
    record_write,
    require_principal,
    require_sponsor,
    require_unflagged,
    require_valid,
    require_write,
    write_policy,
)
from django_spec_agents.utils import write_database


def create_named_agent(
    model: type[NamedAgentT], request: HttpRequest, draft: NamedAgentDraft, *, agent_id: str
) -> NamedAgentT:
    """Save a new agent and the account the policy makes for it, both or neither; return it."""
    policy = write_policy(model)
    agent = new_agent(model, policy, request)
    apply_draft(agent, draft)
    agent.agent_id = agent_id
    agent.charter_tools = []
    using = write_database(agent)
    with transaction.atomic(using=using):
        claim_handle(agent, using)
        require_valid(agent, "handle", "agent_id", *DRAFTED)
        require_unflagged(agent)
        require_write(policy, request, agent)
        if agent.enabled:
            require_sponsor(agent)
        provision(policy, request, agent)
        agent.save(force_insert=True, using=using)
        require_principal(agent)
        record_write(policy, request, agent, "created", using)
    return agent
