from __future__ import annotations

from typing import Any

from django.http import HttpRequest

from django_spec_agents.child_sessions.report_frame import report_frame
from django_spec_agents.child_sessions.types.inbound_kind import InboundKind
from django_spec_agents.child_sessions.types.inbound_queue import InboundQueue
from django_spec_agents.child_sessions.types.report_outcome import ReportOutcome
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
) -> None:
    """Enqueue a settled child's framed report on its parent's inbound queue."""
    content: Any = report_frame(child, agent_id=agent_id, output=output, outcome=outcome).content
    text = "".join(part.content for part in content)
    body = {"text": text, "outcome": outcome, "output": output}
    await queue.enqueue(parent, InboundKind.REPORT, body, request=request, sender=child)


__all__ = ["send_report"]
