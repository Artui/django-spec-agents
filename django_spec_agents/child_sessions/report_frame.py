from __future__ import annotations

from pydantic_ai.framing import register_tag, wrap
from pydantic_ai.messages import TextContent, UserPromptPart

from django_spec_agents.child_sessions.types.message_origin import MessageOrigin
from django_spec_agents.child_sessions.types.report_outcome import ReportOutcome
from django_spec_agents.child_sessions.utils import task_metadata
from django_spec_agents.persistence.types.thread_ref import ThreadRef

_TASK_OUTPUT = register_tag("task_output")
register_tag("task_question")


def report_frame(
    child: ThreadRef,
    *,
    agent_id: str,
    output: str,
    outcome: ReportOutcome = "ok",
    agent_handle: str | None = None,
    shown_name: str | None = None,
) -> UserPromptPart:
    """A settled child's report to its parent, framed as ``<task_output>`` data.

    The frame is upstream's ``DelegationTask.report()`` tag and attributes, rendered with
    ``pydantic_ai.framing.wrap`` so the text keeps its escaping once it crosses a queue: the
    child's output never enters system voice, cannot close its own frame and cannot forge a
    ``<task_question>``. The task id is the child's thread id, and ``outcome`` is on the tag
    only when it is not ``ok``. The text's ``TextContent.metadata``, which the model never
    sees, holds ``origin`` (``task_output``) and ``task``: ``taskId``, ``threadId``,
    ``agentName``, ``outcome`` (``ok`` included) and ``body``, ``output`` unframed.

    ``agent_handle`` and ``shown_name`` say which named agent the child ran as, beside the
    ``agent_id`` of its mount. They go on the tag, escaped, and in ``task`` as ``agentHandle``
    and ``shownName``; each is left out when ``None``. The name is kept on one line.
    """
    shown_name = None if shown_name is None else " ".join(shown_name.split())
    text = wrap(
        _TASK_OUTPUT,
        f"\n{output}\n",
        task_id=child.thread_id,
        agent_name=agent_id,
        agent_handle=agent_handle,
        shown_name=shown_name,
        outcome=None if outcome == "ok" else outcome,
    )
    mark = task_metadata(
        MessageOrigin.TASK_OUTPUT,
        child,
        agent_name=agent_id,
        body=output,
        outcome=outcome,
        agent_handle=agent_handle,
        shown_name=shown_name,
    )
    return UserPromptPart([TextContent(text, metadata=mark)])


__all__ = ["report_frame"]
