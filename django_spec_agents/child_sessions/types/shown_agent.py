from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ShownAgent:
    """A named agent that has a name of its own: its handle, and what a person reads for it.

    The fields are the keys of a queued body and the attributes of a frame's tag."""

    agent_handle: str
    shown_name: str


__all__ = ["ShownAgent"]
