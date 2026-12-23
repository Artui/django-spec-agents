from __future__ import annotations

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class FileNote:
    """What the note beside an attached file says; ``again`` is ``None`` when it gives no way back.

    ``tool`` is the tool the note names, or ``None`` where it names none or ``read_attachment``."""

    name: str
    mime: str
    size: int
    again: Literal["id", "arguments", "repeats"] | None
    tool: str | None = None


__all__ = ["FileNote"]
