from __future__ import annotations

from typing import Protocol


class InstructionsScanResult(Protocol):
    """What one scan found, in the shape of a skill's `SkillScanResult`."""

    @property
    def flagged(self) -> bool:
        """Whether the scanned text matched any pattern."""
        ...

    def summary(self) -> str:
        """What was found, without quoting the scanned text."""
        ...


__all__ = ["InstructionsScanResult"]
