from __future__ import annotations

from enum import StrEnum


class WorkSource(StrEnum):
    """What handed a work item to its agent.

    - `chat`: a person's conversation, through `delegate_to`.
    - `routine`: a routine's firing, when the host enqueues one as work.
    - `agent`: another named agent's run, through `delegate_to` or a child session.
    - `host`: the host's own code, through `enqueue_work`; its default.
    """

    CHAT = "chat"
    ROUTINE = "routine"
    AGENT = "agent"
    HOST = "host"
