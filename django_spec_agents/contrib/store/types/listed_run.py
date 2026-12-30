from __future__ import annotations

from dataclasses import dataclass

from pydantic_ai_harness.step_persistence import ContinuableSnapshot, RunRecord


@dataclass(frozen=True)
class ListedRun:
    """One row of a runs list: the run, and the snapshot a resume of it would start from.

    ``snapshot`` is what ``latest_snapshot(run_id=...)`` answers: the newest complete one, or
    ``None`` where the run has none to resume.
    """

    record: RunRecord
    snapshot: ContinuableSnapshot | None


__all__ = ["ListedRun"]
