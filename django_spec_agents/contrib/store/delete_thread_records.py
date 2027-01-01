from __future__ import annotations

from collections.abc import Collection

from django.db import router, transaction
from django.db.models import Q, QuerySet
from django.utils import timezone

from django_spec_agents.contrib.store.models import (
    StoredInboundMessage,
    StoredRun,
    StoredRunLog,
    StoredThreadRun,
)
from django_spec_agents.contrib.store.utils import (
    delete_steps,
    lock_thread,
    owner_rows,
    run_ids_in,
    saved_conversations,
    step_rows,
)
from django_spec_agents.persistence.types.thread_run_status import ThreadRunStatus


def delete_thread_records(thread_id: str, owner_id: str) -> None:
    """Delete what a thread's runs stored, once no conversation of the owner has its id."""
    with transaction.atomic(using=router.db_for_write(StoredRun)):
        lock_thread(thread_id, owner_id)
        if saved_conversations(thread_id, owner_id).exists():
            return
        threads = owner_rows(StoredThreadRun, owner_id).filter(thread_id=thread_id)
        _end_wait(threads)
        held = threads.filter(lease_expires_at__gte=timezone.now())
        live = list(held.values_list("active_run_id", flat=True))
        logs = owner_rows(StoredRunLog, owner_id).filter(thread_id=thread_id)
        logs.exclude(run_id__in=live).delete()
        owner_rows(StoredInboundMessage, owner_id).filter(thread_id=thread_id).delete()
        named = run_ids_in(step_rows(owner_id, thread_id))
        gone = [name for name in named if not _is_one_of(live, name)]
        delete_steps(gone, owner_id, thread_id)


def _end_wait(threads: QuerySet[StoredThreadRun]) -> None:
    """Leave nothing to resume, now or after a release: a settled wait is idle and holds ``[]``."""
    parked = Q(status=ThreadRunStatus.WAITING) | Q(
        status=ThreadRunStatus.IDLE, waiting__isnull=False
    )
    threads.filter(parked).update(
        status=ThreadRunStatus.IDLE, waiting=None, updated_at=timezone.now()
    )
    threads.filter(prior_status=ThreadRunStatus.WAITING).update(prior_status=ThreadRunStatus.IDLE)
    threads.filter(prior_waiting__isnull=False).update(prior_waiting=None)


def _is_one_of(run_ids: Collection[str], key: str) -> bool:
    """Whether ``key`` names one of ``run_ids``, behind a ``scope:`` a step store may add."""
    return any(key == run_id or key.endswith(f":{run_id}") for run_id in run_ids)


__all__ = ["delete_thread_records"]
