from __future__ import annotations

import logging
from copy import copy
from typing import Any, cast

from asgiref.sync import sync_to_async
from django.http import HttpRequest

from django_spec_agents.child_sessions.send_report import send_report
from django_spec_agents.child_sessions.stored_shown_agent import stored_shown_agent
from django_spec_agents.child_sessions.types.inbound_queue import InboundQueue
from django_spec_agents.child_sessions.waking_inbound_queue import WakingInboundQueue
from django_spec_agents.headless.types.headless_runner import HeadlessRunner
from django_spec_agents.headless.types.headless_start import HeadlessStart
from django_spec_agents.persistence.types.thread_ref import ThreadRef

logger = logging.getLogger(__name__)


class _RunsToFirstStop:
    """A runner whose ``start`` returns once the run has stopped, not once it has begun: a loop that
    closes behind the caller would cancel a run only begun on it. The inbox is closed to a run that
    ``resumed`` with answers until ``start`` returns, so its thread is woken again for the rest."""

    start_lasts_the_run = True

    def __init__(self, runner: HeadlessRunner) -> None:
        self._runner = runner
        self.resumed = False

    def __getattr__(self, name: str) -> Any:
        return getattr(self._runner, name)

    async def start(
        self, agent_id: str, prompt: str, principal: Any, **options: Any
    ) -> HeadlessStart:
        stop = await self._runner.run_to_first_stop(agent_id, prompt, principal, **options)
        self.resumed = "answers" in options
        return HeadlessStart(thread_id=stop.thread_id, run_id=stop.run_id)


async def report_refusal(
    queue: InboundQueue | None,
    parent: ThreadRef | None,
    child: ThreadRef,
    user: Any,
    reason: str,
    *,
    loop_closes: bool = False,
    agents: Any = None,
    handle: str | None = None,
) -> None:
    """Tell ``parent``, when there is one, that ``child`` did not run; a failure is logged."""
    if queue is None or parent is None:
        return
    waits = waking = None
    if (
        loop_closes
        and isinstance(queue, WakingInboundQueue)
        and not getattr(queue.runner, "queued", False)
    ):
        waits, waking = _RunsToFirstStop(queue.runner), copy(queue)
        waking.runner = cast("HeadlessRunner", waits)
    request = HttpRequest()
    request.user = user
    agent_id = child.scope or ""
    try:
        await send_report(
            waking or queue,
            parent,
            child,
            agent_id=agent_id,
            output=reason,
            outcome="failed",
            request=request,
            shown=await sync_to_async(stored_shown_agent)(agents, handle),
        )
        if waits is not None and waking is not None and waits.resumed:
            await waking.wake(parent, request=request)
    except Exception:
        logger.exception("Child %s could not report its refusal to %s.", child, parent)


__all__ = ["report_refusal"]
