from __future__ import annotations

import logging

from django_spec_agents.named_agents.abstract_named_agent import AbstractNamedAgent
from django_spec_agents.named_agents.utils import pause_agents, steward_answers, written_agents

logger = logging.getLogger(__name__)


def disable_agents_without_steward(model: type[AbstractNamedAgent]) -> list[str]:
    """Disable each enabled agent of `model` whose steward may no longer answer for it.

    Returns their handles. `paused_reason` names the steward. An agent whose check raises is
    logged and left as it is. `manage.py run_due_routines` calls it for every named agent model;
    call it yourself where you run no routines. It only tidies: an agent with no valid steward is
    already refused each time it would act. Needs the `[specs]` extra.
    """
    disabled = []
    rows = written_agents(model)
    for agent in rows.filter(enabled=True).order_by("pk").iterator():
        try:
            if steward_answers(agent):
                continue
        except Exception:
            logger.exception("The steward of %r could not be checked.", agent.handle)
            continue
        who = "It has no steward." if agent.steward is None else f"{agent.steward} is its steward."
        reason = f"{who} No one may answer for it now."
        if pause_agents(rows.filter(pk=agent.pk), reason):
            disabled.append(agent.handle)
    return disabled
