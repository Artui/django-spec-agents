from __future__ import annotations

from django_spec_agents.child_sessions.types.inbound_queue import InboundQueue
from django_spec_agents.work_items.utils import WorkItemT, settle_stranded, written_rows


def settle_stranded_work(
    model: type[WorkItemT], *, timeout: float, queue: InboundQueue | None = None
) -> list[WorkItemT]:
    """Fail each item of `model` whose worker died during its run, and return those items.

    A worker that is killed cannot record how its item ended, so the item stays `running`. Call
    this from your scheduler, every few minutes, with the `timeout` and `queue` you gave
    `run_work_item`. An item that has been `running` for a minute longer than `timeout` becomes
    `failed` with a `reason`, and its parent thread gets one `failed` report, whichever of several
    calls comes first. The parent is not told when the person it belongs to may no longer act.

    Nothing runs again: part of the work may have been done. An item within its limit, one that
    no longer runs, and one with no `started_at` are left alone. It queries, so async code calls
    it through `sync_to_async`. Needs the `[specs]` extra.
    """
    return settle_stranded(model, written_rows(model), timeout, queue)
