from __future__ import annotations

from enum import StrEnum


class WidgetScope(StrEnum):
    """Who a widget is for: its owner, or everyone the policy shows shared widgets to."""

    PERSONAL = "personal"
    SHARED = "shared"


__all__ = ["WidgetScope"]
