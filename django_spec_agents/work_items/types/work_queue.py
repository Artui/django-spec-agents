from __future__ import annotations

from dataclasses import dataclass

from django_spec_agents.headless.types.firing_queue import FiringQueue


@dataclass(frozen=True)
class WorkQueue:
    """Where a work item model's items run: the queue, the spec it enqueues, and the chain cap.

    `spec_name` is the name the queue's registry holds the
    [`run_work_item`][django_spec_agents.work_items.run_work_item.run_work_item] spec under.
    `max_chain_length` is how many agents one piece of work may pass through, the people it
    is for not counted: work that would make a longer chain is refused and not queued.
    """

    queue: FiringQueue
    spec_name: str
    max_chain_length: int = 4

    def __post_init__(self) -> None:
        if self.max_chain_length < 1:
            raise ValueError("max_chain_length must be at least 1")
