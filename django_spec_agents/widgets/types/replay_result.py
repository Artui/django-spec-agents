from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from django_spec_agents.widgets.types.replay_status import ReplayStatus


@dataclass(frozen=True)
class ReplayResult:
    """A replayed call's status, and its value as JSON data when, and only when, it is `OK`.

    It never says why a call was refused or failed: the audit line does."""

    status: ReplayStatus
    value: Any = None

    def __post_init__(self) -> None:
        if self.status != ReplayStatus.OK and self.value is not None:
            raise ValueError(f"A {self.status} result carries no value.")


__all__ = ["ReplayResult"]
