from __future__ import annotations

from enum import IntEnum


class AnswerShape(IntEnum):
    """How an expression may answer over rows; a later shape hides an earlier one."""

    ONE = 0
    LIST = 1
    # A sequence: bare for one row, nothing for none.
    MANY = 2
