from __future__ import annotations

from functools import partial
from typing import Any

from django.db import router
from django.db.models import F

from django_spec_agents.policy.charter.types.agent_charter import AgentCharter
from django_spec_agents.utils import sync_answer


def sponsor_answers(agent: Any) -> bool:
    """Whether the agent has a sponsor, still active, whom its policy lets answer for it."""
    from django_service_specs import is_deactivated  # noqa: PLC0415 - the [specs] extra

    policy, sponsor = agent.agent_policy(), agent.sponsor
    if policy is None or sponsor is None or is_deactivated(sponsor):
        return False
    return sync_answer(policy.sponsor_valid(agent))


def pause_agents(rows: Any, reason: str) -> int:
    """Disable those of `rows` still enabled, so a reason already there stays."""
    return rows.filter(enabled=True).update(enabled=False, paused_reason=reason)


def written_agents(model: Any) -> Any:
    """The model's rows where they are written: a replica behind would answer for an old state."""
    return model._default_manager.using(router.db_for_write(model))


def charter_of(model: Any, handle: str) -> AgentCharter:
    """The charter of the agent `handle`, as its row has it now."""
    agent = written_agents(model).get(handle=handle)
    return AgentCharter(
        handle=handle,
        tools=frozenset(agent.charter_tools),
        run_usd=agent.charter_run_usd,
        day_usd=agent.charter_day_usd,
        store=model.spend_store(),
        settle=partial(settle_duty, model, handle),
    )


def settle_duty(model: Any, handle: str, reason: str | None, stop: bool) -> None:
    """Count how a standing duty ended, `None` for well, and disable an agent that failed out."""
    rows = written_agents(model).filter(handle=handle)
    if reason is None:
        rows.update(charter_failures=0)
    elif stop:
        pause_agents(rows, f"Its own work was stopped: {reason}")
    else:
        rows.update(charter_failures=F("charter_failures") + 1)
        spent = rows.filter(charter_failures__gte=F("charter_max_failures"))
        pause_agents(spent, f"Its own work failed too often in a row: {reason}")
