from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class WaitingConnector:
    """A parked call's connector as the run stopped; ``can_always_allow`` is ``None`` if unknown."""

    id: str
    name: str
    host: str
    editable: bool
    shared_credential: bool
    can_always_allow: bool | None = None


__all__ = ["WaitingConnector"]
