from __future__ import annotations

from typing import Any

from django.http import HttpRequest

from django_spec_agents.child_sessions.report_frame import report_frame
from django_spec_agents.child_sessions.types.inbound_kind import InboundKind
from django_spec_agents.child_sessions.types.inbound_queue import InboundQueue
from django_spec_agents.child_sessions.types.report_outcome import ReportOutcome
from django_spec_agents.child_sessions.types.shown_agent import ShownAgent
from django_spec_agents.child_sessions.utils import shown_keys
from django_spec_agents.persistence.types.thread_ref import ThreadRef


async def send_report(
    queue: InboundQueue,
    parent: ThreadRef,
    child: ThreadRef,
    *,
    agent_id: str,
    output: str,
    outcome: ReportOutcome,
    request: HttpRequest,
    shown: ShownAgent | None = None,
) -> None:
    """Enqueue a settled child's framed report on its parent's inbound queue."""
    names = shown_keys(shown)
    frame = report_frame(child, agent_id=agent_id, output=output, outcome=outcome, **names)
    content: Any = frame.content
    text = "".join(part.content for part in content)
    body = {"text": text, "outcome": outcome, "output": output, **names}
    await queue.enqueue(parent, InboundKind.REPORT, body, request=request, sender=child)


__all__ = ["send_report"]
