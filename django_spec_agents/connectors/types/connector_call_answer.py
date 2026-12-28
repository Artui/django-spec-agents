from __future__ import annotations

from enum import StrEnum


class ConnectorCallAnswer(StrEnum):
    """What a policy's optional `recheck_call` says of one connector call, just before it."""

    GO = "go"
    """The caller may use the connector, and a stored always-allow for the tool stands."""

    ASK = "ask"
    """The caller may use the connector, and a person approves the call. An approved call goes."""

    REFUSE = "refuse"
    """The caller may no longer use the connector: an approved call is refused too."""


__all__ = ["ConnectorCallAnswer"]
