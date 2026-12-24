from __future__ import annotations

import logging
from copy import copy
from typing import Any, cast

from django.http import HttpRequest

from django_spec_agents.child_sessions.send_report import send_report
from django_spec_agents.child_sessions.types.inbound_queue import InboundQueue
from django_spec_agents.child_sessions.waking_inbound_queue import WakingInboundQueue
from django_spec_agents.headless.types.headless_runner import HeadlessRunner
from django_spec_agents.headless.types.headless_start import HeadlessStart
from django_spec_agents.persistence.types.thread_ref import ThreadRef

logger = logging.getLogger(__name__)


class _RunsToFirstStop:
    """A runner whose ``start`` returns once the run has stopped, not once it has begun: a loop that
    closes behind the caller would cancel a run only begun on it."""

    def __init__(self, runner: HeadlessRunner) -> None:
        self._runner = runner

    def __getattr__(self, name: str) -> Any:
        return getattr(self._runner, name)

    async def start(
        self, agent_id: str, prompt: str, principal: Any, **options: Any
    ) -> HeadlessStart:
        stop = await self._runner.run_to_first_stop(agent_id, prompt, principal, **options)
        return HeadlessStart(thread_id=stop.thread_id, run_id=stop.run_id)


async def report_refusal(
    queue: InboundQueue | None,
    parent: ThreadRef | None,
    child: ThreadRef,
    user: Any,
    reason: str,
    *,
    loop_closes: bool = False,
) -> None:
    """Tell ``parent``, when there is one, that ``child`` did not run; a failure is logged."""
    if queue is None or parent is None:
        return
    waking = loop_closes and isinstance(queue, WakingInboundQueue)
    if waking and not getattr(queue.runner, "queued", False):
        queue = copy(queue)
        queue.runner = cast("HeadlessRunner", _RunsToFirstStop(queue.runner))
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
