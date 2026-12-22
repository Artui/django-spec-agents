from __future__ import annotations

import logging
from typing import Any

from django.http import HttpRequest

from django_spec_agents.child_sessions.send_report import send_report
from django_spec_agents.child_sessions.types.inbound_queue import InboundQueue
from django_spec_agents.persistence.types.thread_ref import ThreadRef

logger = logging.getLogger(__name__)


async def report_refusal(
    queue: InboundQueue | None, parent: ThreadRef | None, child: ThreadRef, user: Any, reason: str
) -> None:
    """Tell ``parent``, when there is one, that ``child`` did not run; a failure is logged."""
    if queue is None or parent is None:
        return
    request = HttpRequest()
    request.user = user
    agent_id = child.scope or ""
    try:
        await send_report(
            queue,
            parent,
            child,
            agent_id=agent_id,
            output=reason,
            outcome="failed",
            request=request,
        )
    except Exception:
        logger.exception("Child %s could not report its refusal to %s.", child, parent)


__all__ = ["report_refusal"]
