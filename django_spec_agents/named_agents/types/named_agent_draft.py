from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class NamedAgentDraft:
    """What a person writes about a named agent. A write replaces all three."""

    name: str
    description: str
    instructions: str


__all__ = ["NamedAgentDraft"]
