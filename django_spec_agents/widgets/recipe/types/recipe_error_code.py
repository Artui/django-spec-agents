from __future__ import annotations

from enum import StrEnum


class RecipeErrorCode(StrEnum):
    """Why a recipe, or one of its paths, gave no value.

    - `unsupported`, `invalid`: `parse_recipe` refused the document.
    - `unavailable`: no child process could start, or none was free in time.
    - `missing_result`, `results_too_large`, `not_data`: the results passed in.
    - `refused_function`: the expression names `$now`, `$millis`, `$random` or `$eval`.
    - `timeout`, `out_of_memory`, `too_deep`, `output_too_large`: a limit stopped it.
    - `non_finite`, `no_value`: it answered infinity or NaN, or nothing at all.
    - `failed`: any other error, the expression's own or the end of its process.
    - `not_run`: a path before it ended the process they share.
    """

    UNSUPPORTED = "unsupported"
    INVALID = "invalid"
    UNAVAILABLE = "unavailable"
    MISSING_RESULT = "missing_result"
    RESULTS_TOO_LARGE = "results_too_large"
    NOT_DATA = "not_data"
    REFUSED_FUNCTION = "refused_function"
    TIMEOUT = "timeout"
    OUT_OF_MEMORY = "out_of_memory"
    TOO_DEEP = "too_deep"
    OUTPUT_TOO_LARGE = "output_too_large"
    NON_FINITE = "non_finite"
    NO_VALUE = "no_value"
    FAILED = "failed"
    NOT_RUN = "not_run"
