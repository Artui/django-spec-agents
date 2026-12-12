from __future__ import annotations

from enum import StrEnum


class ReplayMode(StrEnum):
    """Why a call is replayed: to refresh a widget, or as an action a person took on it."""

    REFRESH = "refresh"
    ACTION = "action"


__all__ = ["ReplayMode"]
