from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True)
class AgentLimits:
    """What a named agent may spend, `None` for no ceiling, and the tools it may use unasked.

    A write replaces all three."""

    run_usd: Decimal | None
    day_usd: Decimal | None
    tools: Sequence[str]


__all__ = ["AgentLimits"]
