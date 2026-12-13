from __future__ import annotations

from enum import StrEnum


class WidgetMode(StrEnum):
    """How a widget was saved: `LIVE` refreshes through its recipe, `SNAPSHOT` never changes."""

    LIVE = "live"
    SNAPSHOT = "snapshot"


__all__ = ["WidgetMode"]
