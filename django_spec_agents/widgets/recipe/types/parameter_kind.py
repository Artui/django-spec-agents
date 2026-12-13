from __future__ import annotations

from enum import StrEnum


class ParameterKind(StrEnum):
    """What a recipe parameter stands for, read in the recipe's timezone at one instant.

    Every kind but `now` is an ISO date; `now` is an ISO datetime with its offset. A week
    runs Monday to Sunday, and each `_end` is the last day inside its period.
    """

    TODAY = "today"
    NOW = "now"
    WEEK_START = "week_start"
    WEEK_END = "week_end"
    MONTH_START = "month_start"
    MONTH_END = "month_end"
    DAYS_AGO = "days_ago"
