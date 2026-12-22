from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class WorkDispatch:
    """What the [`run_work_item`][django_spec_agents.work_items.run_work_item.run_work_item]
    spec takes: the primary key of the item to run, as text."""

    work_item_id: str
