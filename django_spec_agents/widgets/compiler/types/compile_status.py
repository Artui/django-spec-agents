from __future__ import annotations

from enum import StrEnum


class CompileStatus(StrEnum):
    """How a compile ended, which is why the paths it left frozen are frozen.

    - `complete`: the model's last draft passed whole, so a frozen path is one it left out.
    - `drafts_spent`: the last draft allowed still failed somewhere.
    - `timed_out`: the time ran out.
    - `model_failed`: the model could not be built, or its provider failed.
    - `unavailable`: no child process could start to check a draft, or none was free in time.
    - `no_calls`: no tool call a refresh may make, or no data that a pointer can name. No
      model was asked.

    Whatever the status, paths proven before the end are bound.
    """

    COMPLETE = "complete"
    DRAFTS_SPENT = "drafts_spent"
    TIMED_OUT = "timed_out"
    MODEL_FAILED = "model_failed"
    UNAVAILABLE = "unavailable"
    NO_CALLS = "no_calls"
