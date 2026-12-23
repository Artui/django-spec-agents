from __future__ import annotations

from typing import Any

from django.db.models import Q
from django.utils import timezone

from django_spec_agents.child_sessions.types.child_session import ChildSession
from django_spec_agents.child_sessions.types.child_session_receipt import ChildSessionReceipt
from django_spec_agents.child_sessions.types.child_session_refusal import ChildSessionRefusal
from django_spec_agents.headless.types.firing_state import FiringState
from django_spec_agents.persistence.types.child_lineage_record import ChildLineageRecord
from django_spec_agents.persistence.types.run_end_reason import RunEndReason
from django_spec_agents.persistence.types.thread_ref import ThreadRef
from django_spec_agents.persistence.types.thread_run_status import ThreadRunStatus
from django_spec_agents.work_items.abstract_work_item import AbstractWorkItem
from django_spec_agents.work_items.hand_on import hand_on
from django_spec_agents.work_items.types.work_source import WorkSource
from django_spec_agents.work_items.types.work_state import WorkState
from django_spec_agents.work_items.utils import STRANDED, UNCHECKED, written_rows

# With these reasons only the row can say it failed; one whose own run failed is not kept here.
_NOT_YET_LISTED = Q(state__in=(WorkState.QUEUED, WorkState.RUNNING, WorkState.REFUSED)) | Q(
    state=WorkState.FAILED, reason__in=(UNCHECKED, STRANDED)
)


class QueuedChildren:
    """A person's work items that no conversation shows yet, as child sessions."""

    def __init__(self, model: type[AbstractWorkItem]) -> None:
        self._model = model

    def start(
        self,
        deps: Any,
        handle: str,
        agent_id: str,
        task: str,
        parent: ThreadRef,
        lineage: ChildLineageRecord,
        parent_run_id: str | None,
    ) -> ChildSessionReceipt | ChildSessionRefusal:
        """Queue a child for the named agent `handle`, which must run `agent_id`."""
        return hand_on(
            self._model,
            deps,
            handle,
            task,
            source=WorkSource.AGENT,
            parent=parent,
            lineage=lineage,
            parent_run_id=parent_run_id,
            agent_id=agent_id,
        )

    def under(self, parent: ThreadRef, user: Any, listed: set[ThreadRef]) -> list[ChildSession]:
        """`parent`'s items whose threads are not in `listed`, oldest first."""
        items = written_rows(self._model).filter(
            _NOT_YET_LISTED,
            requester_id=str(user.pk),
            parent_thread_id=parent.thread_id,
            parent_scope=parent.scope,
        )
        items = items.order_by("created_at", "pk")
        return [self._session(i) for i in items if i.thread not in listed]

    def live_count(self, user: Any) -> int:
        """How many of the person's items under any thread wait for a worker."""
        items = written_rows(self._model).filter(
            requester_id=str(user.pk), parent_thread_id__isnull=False, state=WorkState.QUEUED
        )
        return sum(self._session(item).live for item in items)

    def cancel(self, thread: ThreadRef, user: Any) -> bool:
        """Cancel `thread`'s queued item, or ask its running one to stop; whether it had one."""
        items = self._of(thread, user)
        return bool(
            items.filter(state=WorkState.QUEUED).update(state=WorkState.CANCELLED)
            or items.filter(state=WorkState.RUNNING).update(cancel_requested_at=timezone.now())
        )

    def after_cancel(self, thread: ThreadRef, user: Any, stopped: bool) -> tuple[bool, bool]:
        """Whether `thread`'s item is cancelled, or still runs, now the runner said `stopped`."""
        items = self._of(thread, user)
        if stopped:
            items.filter(state=WorkState.RUNNING).update(state=WorkState.CANCELLED)
        state = items.values_list("state", flat=True).get()
        return state == WorkState.CANCELLED, state == WorkState.RUNNING

    def _of(self, thread: ThreadRef, user: Any) -> Any:
        return written_rows(self._model).filter(
            requester_id=str(user.pk), agent_id=thread.scope, thread_id=thread.thread_id
        )

    def _session(self, item: AbstractWorkItem) -> ChildSession:
        if item.state in (WorkState.REFUSED, WorkState.FAILED):
            return ChildSession(item.thread, ThreadRunStatus.FAILED, reason=RunEndReason.ERROR)
        work_queue = self._model.work_queue()
        assert work_queue is not None and item.queue_run_id is not None
        if work_queue.queue.state(item.queue_run_id) is FiringState.PENDING:
            return ChildSession(item.thread, ThreadRunStatus.RUNNING)
        lost = RunEndReason.INTERRUPTED
        return ChildSession(item.thread, ThreadRunStatus.FAILED, reason=lost)
