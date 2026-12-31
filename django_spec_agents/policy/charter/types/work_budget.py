from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True)
class WorkBudget:
    """What every run of one work item's thread may spend together, in dollars."""

    thread_id: str
    usd: Decimal


__all__ = ["WorkBudget"]
