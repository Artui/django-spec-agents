from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from dataclasses import asdict
from typing import Any

from django.utils.functional import Promise
from pydantic_ai.tools import RunContext

from django_spec_agents.child_sessions.child_lineage import ChildLineage
from django_spec_agents.child_sessions.types.message_origin import MessageOrigin
from django_spec_agents.child_sessions.types.message_origin_key import MESSAGE_ORIGIN_KEY
from django_spec_agents.child_sessions.types.message_task_key import MESSAGE_TASK_KEY
from django_spec_agents.child_sessions.types.shown_agent import ShownAgent
from django_spec_agents.persistence.types.thread_ref import ThreadRef
from django_spec_agents.utils import sync_answer

logger = logging.getLogger(__name__)


def current_lineage(ctx: RunContext[Any]) -> ChildLineage | None:
    """The lineage of the child thread this run is in, or ``None`` in a root thread."""
    found = ctx.capabilities.get("child_session_lineage")
    return found if isinstance(found, ChildLineage) else None


def read_shown_agent(handle: str, ask: Callable[[], Any]) -> ShownAgent | None:
    """The name `ask` answers, unless it fails, which is logged, or only repeats the handle."""
    try:
        answer = sync_answer(ask())
        if not isinstance(answer, (str, Promise)):
            raise TypeError("shown_name() must return text, and not be async.")
        name = " ".join(str(answer).split())
    except Exception:
        logger.exception("The name of the agent %r could not be read.", handle)
        return None
    return ShownAgent(handle, name) if name and name != handle else None


def shown_keys(shown: ShownAgent | None) -> dict[str, str]:
    """What a queued body adds for a child's agent; nothing for one with no name of its own."""
    return {} if shown is None else asdict(shown)


def queued_shown_keys(body: Mapping[str, Any]) -> dict[str, str]:
    """`shown_keys` read back from a queued body, which one of an older release does not hold."""
    handle, name = body.get("agent_handle"), body.get("shown_name")
    known = isinstance(handle, str) and isinstance(name, str)
    return shown_keys(ShownAgent(handle, name)) if known else {}


def task_metadata(
    origin: MessageOrigin,
    child: ThreadRef | None,
    *,
    agent_name: str | None,
    body: str | None,
    outcome: str | None = None,
    question_id: str | None = None,
    agent_handle: str | None = None,
    shown_name: str | None = None,
) -> dict[str, Any]:
    """The metadata of a report or question part, leaving out each field that is not known."""
    thread_id = None if child is None else child.thread_id
    fields = {
        "taskId": thread_id,
        "threadId": thread_id,
        "agentName": agent_name,
        "agentHandle": agent_handle,
        "shownName": shown_name,
        "outcome": outcome,
        "questionId": question_id,
        "body": body,
    }
    known = {key: value for key, value in fields.items() if value is not None}
    return {MESSAGE_ORIGIN_KEY: origin.value, MESSAGE_TASK_KEY: known}
