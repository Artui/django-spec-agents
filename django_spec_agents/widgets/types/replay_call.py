from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Literal


@dataclass(frozen=True)
class ReplayCall:
    """One saved tool call: the leaf toolset's id, the name the model called, the arguments.

    `side="client"` marks a tool the browser runs, which no toolset here serves."""

    toolset_id: str | None
    tool_name: str
    arguments: Mapping[str, Any] = field(default_factory=dict)
    side: Literal["server", "client"] = "server"


__all__ = ["ReplayCall"]
