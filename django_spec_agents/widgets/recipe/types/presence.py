from __future__ import annotations

from enum import IntEnum


class Presence(IntEnum):
    """What is known of a path's rows: nothing, that one was picked, or that some are there."""

    UNKNOWN = 0
    PICKED = 1
    FILLED = 2
