from __future__ import annotations

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.http import HttpRequest

from django_spec_agents.named_agents.types.agent_limits import AgentLimits
from django_spec_agents.named_agents.types.named_agent_policy import NamedAgentT
from django_spec_agents.named_agents.utils import (
    lock_agent,
    may_set_limits,
    record_write,
    require_valid,
    require_write,
    write_policy,
)
from django_spec_agents.utils import write_database

_CEILINGS = ("charter_run_usd", "charter_day_usd")


def set_agent_limits(request: HttpRequest, agent: NamedAgentT, limits: AgentLimits) -> NamedAgentT:
    """Replace the limits on `agent`'s row, if `can_write` and `can_set_limits` both admit it."""
    policy, using = write_policy(type(agent)), write_database(agent)

    def require_limits() -> None:
        require_write(policy, request, stored)
        if not may_set_limits(policy, request, stored):
            raise PermissionDenied("This caller may not set the limits of this agent.")

    with transaction.atomic(using=using):
        stored = lock_agent(agent, using)
        require_limits()
        stored.charter_run_usd, stored.charter_day_usd = limits.run_usd, limits.day_usd
        stored.charter_tools = _tool_names(limits)
        require_valid(stored, *_CEILINGS)
        for field in _CEILINGS:
            if (getattr(stored, field) or 0) < 0:
                raise ValidationError({field: "A ceiling is not negative."})
        require_limits()
        stored.save(using=using, update_fields=[*_CEILINGS, "charter_tools", "updated_at"])
        record_write(policy, request, stored, "limited", using)
    return stored


def _tool_names(limits: AgentLimits) -> list[str]:
    tools = limits.tools
    if isinstance(tools, str) or not all(isinstance(tool, str) and tool for tool in tools):
        raise ValidationError({"charter_tools": "Name each tool by its name."})
    return list(dict.fromkeys(tools))
