from __future__ import annotations

from enum import StrEnum


class RecipeErrorCode(StrEnum):
    """Why a recipe, or one of its paths, gave no value."""

    UNSUPPORTED = "unsupported"
    INVALID = "invalid"
    PROFILE = "profile"
    MISSING_RESULT = "missing_result"
    RESULTS_TOO_LARGE = "results_too_large"
    TIMEOUT = "timeout"
    TOO_DEEP = "too_deep"
    TOO_MANY_ITEMS = "too_many_items"
    VALUE_TOO_LARGE = "value_too_large"
    OUTPUT_TOO_LARGE = "output_too_large"
    COLLAPSED_LIST = "collapsed_list"
    PROSE = "prose"
    NON_FINITE = "non_finite"
    NO_VALUE = "no_value"
    NOT_DATA = "not_data"
    FAILED = "failed"
