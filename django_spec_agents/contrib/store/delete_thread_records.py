from __future__ import annotations

from collections.abc import Collection
from typing import Any

from django.db import router, transaction
from django.db.models import F, Model, QuerySet
from django.utils import timezone

from django_spec_agents.contrib.store.models import (
    StoredConversation,
    StoredInboundMessage,
    StoredRun,
    StoredRunLog,
    StoredSnapshot,
    StoredSnapshotKey,
    StoredStepEvent,
    StoredThreadRun,
    StoredToolEffect,
)
from django_spec_agents.contrib.store.utils import unkey_thread
from django_spec_agents.persistence.types.thread_run_status import ThreadRunStatus

_BATCH = 500


def delete_thread_records(thread_id: str, owner_id: str) -> None:
    """Delete what a thread's runs stored, once no conversation of the owner has its id."""
    with transaction.atomic(using=router.db_for_write(StoredRun)):
        threads = _rows(StoredThreadRun, owner_id).filter(thread_id=thread_id)
        _lock(threads, thread_id, owner_id)
        if _has_conversation(thread_id, owner_id):
            return
        _end_wait(threads)
        held = threads.filter(lease_expires_at__gte=timezone.now())
        live = list(held.values_list("active_run_id", flat=True))
        logs = _rows(StoredRunLog, owner_id).filter(thread_id=thread_id)
        logs.exclude(run_id__in=live).delete()
        _rows(StoredInboundMessage, owner_id).filter(thread_id=thread_id).delete()
        _delete_steps(thread_id, owner_id, live)


def _lock(threads: QuerySet[StoredThreadRun], thread_id: str, owner_id: str) -> None:
    """Before the count: two copies deleted at once would each see the other's conversation."""
    if threads.update(updated_at=F("updated_at")):
        return
    for model, thread, at in (
        (StoredRun, "conversation_id", "started_at"),
        (StoredSnapshot, "conversation_id", "timestamp"),
        (StoredStepEvent, "conversation_id", "timestamp"),
        (StoredRunLog, "thread_id", "started_at"),
        (StoredInboundMessage, "thread_id", "created_at"),
    ):
        rows = _rows(model, owner_id).filter(**{thread: thread_id})
        oldest = rows.order_by(at, "pk").values_list("pk", flat=True).first()
        if rows.filter(pk=oldest).update(**{at: F(at)}):
            return


def _has_conversation(thread_id: str, owner_id: str) -> bool:
    keys = _rows(StoredConversation, owner_id).filter(thread_id__endswith=thread_id)
    return any(
        key == thread_id or unkey_thread(key).thread_id == thread_id
        for key in keys.values_list("thread_id", flat=True)
    )


def _end_wait(threads: QuerySet[StoredThreadRun]) -> None:
    threads.filter(status=ThreadRunStatus.WAITING).update(
        status=ThreadRunStatus.IDLE, waiting=None, updated_at=timezone.now()
    )
    threads.filter(prior_status=ThreadRunStatus.WAITING).update(
        prior_status=ThreadRunStatus.IDLE, prior_waiting=None
    )


def _delete_steps(thread_id: str, owner_id: str, live: Collection[str]) -> None:
    """Without a run store a live run is not known, so its later rows may have no ``StoredRun``."""
    tables = [
        _rows(model, owner_id).filter(conversation_id=thread_id)
        for model in (StoredSnapshot, StoredStepEvent, StoredRun)
    ]
    named = {name for rows in tables for name in rows.values_list("run_id", flat=True).distinct()}
    gone = sorted(name for name in named if not _is_one_of(live, name))
    for start in range(0, len(gone), _BATCH):
        batch = gone[start : start + _BATCH]
        elsewhere = _rows(StoredRun, owner_id).filter(run_id__in=batch)
        others = list(elsewhere.exclude(conversation_id=thread_id).values_list("run_id", flat=True))
        for model in (StoredToolEffect, StoredSnapshotKey):
            _rows(model, owner_id).filter(run_id__in=batch).exclude(run_id__in=others).delete()
        for rows in tables:
            rows.filter(run_id__in=batch).only("pk").delete()


def _is_one_of(run_ids: Collection[str], key: str) -> bool:
    """Whether ``key`` names one of ``run_ids``, behind a ``scope:`` a step store may add."""
    return any(key == run_id or key.endswith(f":{run_id}") for run_id in run_ids)


def _rows(model: type[Model], owner_id: str) -> QuerySet[Any]:
    """The owner's rows where they are written: a replica behind would mislead the delete."""
    manager = model._default_manager.using(router.db_for_write(model))
    return manager.filter(owner_id=owner_id)


__all__ = ["delete_thread_records"]
