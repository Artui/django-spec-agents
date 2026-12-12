from __future__ import annotations

from enum import StrEnum


class ProfileRule(StrEnum):
    """The rule of profile 1 an expression breaks."""

    SYNTAX = "syntax"
    REGEX = "regex"
    CONSTRUCT = "construct"
    FUNCTION = "function"
    NAME = "name"
    PARAMETER = "parameter"
    LITERAL = "literal"
    PROSE = "prose"
    SINGLETON = "singleton"
    EMPTY = "empty"
    DIVISION = "division"
    COMPLEXITY = "complexity"
