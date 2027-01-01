from __future__ import annotations

from pydantic import Field
from pydantic.dataclasses import dataclass

from django_spec_agents.child_sessions.types.receipt_note import RECEIPT_NOTE


@dataclass(frozen=True)
class ChildSessionReceipt:
    """What ``start_session`` and ``delegate_to`` return: the child's ``(agent_id, thread_id)``.

    The tool result is the part of a delegation that persists, so a client finds the
    child's thread here after a reload. ``run_id`` is ``None`` for work queued for a named agent,
    whose run has not started yet. ``handle`` is the agent ``delegate_to`` gave the work to, which
    an approval may have changed from the stored call; ``start_session`` leaves it ``None``.
    ``shown_name`` is what a person reads for that agent, and is left out of the payload when
    ``None``, as for an agent with no name of its own.
    """

    agent_id: str
    thread_id: str
    run_id: str | None
    note: str = RECEIPT_NOTE
    handle: str | None = None
    # Only pydantic's own dataclass takes `exclude_if`: the standard library's fails to serialise.
    shown_name: str | None = Field(default=None, exclude_if=lambda name: name is None)


__all__ = ["ChildSessionReceipt"]
