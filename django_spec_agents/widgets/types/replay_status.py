from __future__ import annotations

from enum import StrEnum


class ReplayStatus(StrEnum):
    """What became of a replayed call. `REFUSED` is this viewer or this mode, `UNAVAILABLE` a
    tool or toolset gone, changed or from a capability given as a function, `FAILED` the call
    itself, `CLIENT` a browser's tool."""

    OK = "ok"
    REFUSED = "refused"
    UNAVAILABLE = "unavailable"
    FAILED = "failed"
    CLIENT = "client"


__all__ = ["ReplayStatus"]
