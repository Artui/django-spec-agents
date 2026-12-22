from __future__ import annotations

from typing import Any

from django_spec_agents.child_sessions.types.child_session_receipt import ChildSessionReceipt
from django_spec_agents.child_sessions.types.child_session_refusal import ChildSessionRefusal
from django_spec_agents.persistence.types.child_lineage_record import ChildLineageRecord
from django_spec_agents.persistence.types.thread_ref import ThreadRef
from django_spec_agents.work_items.abstract_work_item import AbstractWorkItem
from django_spec_agents.work_items.enqueue_work import enqueue_work
from django_spec_agents.work_items.types.work_source import WorkSource
from django_spec_agents.work_items.utils import run_chain
from django_spec_agents.work_items.work_refused_error import WorkRefusedError


def hand_on(
    model: type[AbstractWorkItem],
    deps: Any,
    handle: str,
    task: str,
    *,
    source: WorkSource,
    parent: ThreadRef,
    lineage: ChildLineageRecord,
    parent_run_id: str | None,
    agent_id: str | None = None,
) -> ChildSessionReceipt | ChildSessionRefusal:
    """Enqueue a run's work for ``handle``, and tell the model what came of it."""
    try:
        item = enqueue_work(
            model,
            handle,
            task,
            run_chain(deps),
            source=source,
            parent=parent,
            lineage=lineage,
            parent_run_id=parent_run_id,
            agent_id=agent_id,
        )
    except WorkRefusedError as error:
        return ChildSessionRefusal(error.refused, error.reason)
    return ChildSessionReceipt(agent_id=item.agent_id, thread_id=item.thread_id, run_id=None)
