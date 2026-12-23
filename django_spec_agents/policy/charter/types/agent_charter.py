from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any


@dataclass
class AgentCharter:
    """What bounds one run of a named agent, read from its row as the run's deps are made.

    `settle(reason, stop)` tells the row how a standing duty's run ended."""

    handle: str
    tools: frozenset[str]
    run_usd: Decimal | None
    day_usd: Decimal | None
    store: Any
    settle: Callable[[str | None, bool], None]
    runs: set[str] = field(default_factory=set)


__all__ = ["AgentCharter"]
