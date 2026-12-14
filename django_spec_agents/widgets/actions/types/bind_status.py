from __future__ import annotations

from enum import StrEnum


class BindStatus(StrEnum):
    """How `bind_actions` ended.

    - `complete`: the model answered. A button still unbound is one it left out, or one whose
      proposal failed a check.
    - `nothing_to_bind`: no button, or no listed tool that the saver has and that writes. No
      model was asked.
    - `timed_out`: the time ran out, and nothing is bound.
    - `model_failed`: the model could not be built, its provider failed, or its answer could
      not be read. Nothing is bound.
    """

    COMPLETE = "complete"
    NOTHING_TO_BIND = "nothing_to_bind"
    TIMED_OUT = "timed_out"
    MODEL_FAILED = "model_failed"


__all__ = ["BindStatus"]
