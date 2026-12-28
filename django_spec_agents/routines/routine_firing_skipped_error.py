from __future__ import annotations

from django_spec_agents.routines.routine_firing_refused_error import RoutineFiringRefusedError


class RoutineFiringSkippedError(RoutineFiringRefusedError):
    """A routine may not fire this time, and stays on: a policy's `can_run` raises it.

    `reason` says why, in words a person who asked for the firing may read. The sweep moves the
    routine to its next firing, where any other `RoutineFiringRefusedError` pauses it.
    """

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
