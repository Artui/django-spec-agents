from __future__ import annotations

from typing import Any


class RunNotParkedError(ValueError):
    """Raised by ``claim(..., resumes=...)`` when the thread is not waiting on the run it resumes.

    The thread is running (another resume may have won it), idle (unless its
    wait was settled), failed, parked on another run, or its run's lease
    lapsed. Nothing was written; ``run_id`` names the run the claim meant to
    resume, and ``active_run_id`` the thread's live holder, if any. A transport
    maps it to a conflict answer, not a server error.
    """

    def __init__(self, message: str, *, run_id: str, active_run_id: str | None = None) -> None:
        super().__init__(message)
        self.run_id = run_id
        self.active_run_id = active_run_id

    def __reduce__(self) -> tuple[Any, ...]:
        """An exception is rebuilt from `args` alone, which `__init__` refuses."""
        return ValueError.__new__, (type(self), *self.args), self.__dict__


__all__ = ["RunNotParkedError"]
