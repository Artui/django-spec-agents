from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ConnectorLimits:
    """The bounds on one connector call: a result over `max_result_bytes` or a call past
    `call_timeout` seconds is refused, never truncated."""

    max_result_bytes: int = 262_144
    call_timeout: float = 60.0
