from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from django_spec_agents.policy.charter.types.work_budget import WorkBudget


@dataclass
class AgentCharter:
    """What one run of a named agent is held to and told, read from its row as its deps are made.

    `settle(reason, stop)` tells the row how a duty's run ended. `work` is its item's budget."""

    handle: str
    tools: frozenset[str]
    run_usd: Decimal | None
    day_usd: Decimal | None
    store: Any
    settle: Callable[[str | None, bool], None]
    runs: set[str] = field(default_factory=set)
    work: WorkBudget | None = None
    instructions: str = ""
    shown_name: str | None = field(default=None, kw_only=True)


__all__ = ["AgentCharter"]
