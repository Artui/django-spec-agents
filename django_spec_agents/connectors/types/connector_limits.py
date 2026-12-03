from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ConnectorLimits:
    """The bounds on one connector call and one view read: past `max_result_bytes`,
    `call_timeout`, `max_view_bytes` (the decoded HTML) or `view_timeout` seconds, refused."""

    max_result_bytes: int = 262_144
    call_timeout: float = 60.0
    max_view_bytes: int = 1_048_576
    view_timeout: float = 15.0
