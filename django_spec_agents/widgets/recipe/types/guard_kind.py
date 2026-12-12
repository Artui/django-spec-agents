from __future__ import annotations

from enum import StrEnum


class GuardKind(StrEnum):
    """What a tested condition tells about a value: not 0, not nothing, or at least one row."""

    NONZERO = "nonzero"
    PRESENT = "present"
    FILLED = "filled"
