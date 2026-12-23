from __future__ import annotations

from enum import StrEnum


class WorkState(StrEnum):
    """Where a work item stands, up to the first stop of its run.

    - `queued`: it waits for a worker.
    - `running`: a worker took it, and nothing has said yet how it ended.
    - `waiting`: its run parked, on an approval or a question. The later runs of its thread
      are the transport's, so the thread's run state, not the item, says how it goes on.
    - `done`: its run completed.
    - `failed`: its run raised or timed out, or its worker died, which `reason` says.
    - `refused`: the worker refused it before any run, and `reason` says why.
    - `cancelled`: it was cancelled, before its run or during it.

    An item that has ended keeps how it ended: a run that outlives that changes nothing.
    """

    QUEUED = "queued"
    RUNNING = "running"
    WAITING = "waiting"
    DONE = "done"
    FAILED = "failed"
    REFUSED = "refused"
    CANCELLED = "cancelled"
