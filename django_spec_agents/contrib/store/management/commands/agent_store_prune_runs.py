from __future__ import annotations

from argparse import ArgumentParser
from collections import Counter
from collections.abc import Iterator
from datetime import datetime
from typing import Any

from django.core.management.base import BaseCommand
from django.db import router, transaction
from django.db.models import F, Max, Q
from django.utils import timezone

from django_spec_agents.contrib.store.models import (
    StoredApprovalClaim,
    StoredInboundMessage,
    StoredMemoryOperation,
    StoredRun,
    StoredRunLog,
    StoredSnapshot,
    StoredStepEvent,
    StoredThreadRun,
    StoredToolEffect,
)
from django_spec_agents.contrib.store.utils import (
    RUN_BATCH,
    delete_steps,
    lock_thread,
    owner_rows,
    parse_age,
    run_ids_in,
    saved_conversations,
    step_rows,
    thread_waits,
)
from django_spec_agents.persistence.types.thread_run_status import ThreadRunStatus

_RUNS = "runs"
_TIMES = ((StoredRun, "started_at"), (StoredSnapshot, "timestamp"), (StoredStepEvent, "timestamp"))


class Command(BaseCommand):
    """Delete what the runs of threads idle for longer than an age stored."""

    help = (
        "Delete the runs, snapshots, step events and tool effects of each thread whose last "
        "activity is older than an age, all of its runs together, and the memory receipts older "
        "than that age. Never a live or a waiting thread's, nor any approval claim."
    )

    def add_arguments(self, parser: ArgumentParser) -> None:
        parser.add_argument(
            "--older-than",
            required=True,
            help=(
                "How long a thread's runs outlive its last activity, as a number with a unit: "
                "24h, 90d. A bare number means hours. No run of a pruned thread can be resumed "
                "or forked, so there is no default."
            ),
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Report what would be deleted, and delete nothing.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        before = timezone.now() - parse_age(options["older_than"])
        dry_run: bool = options["dry_run"]
        counts: Counter[str] = Counter()
        for owner_id, conversation_id, run_id in _idle_candidates(before):
            counts += _prune(owner_id, conversation_id, run_id, before, dry_run)
        receipts = _prune_receipts(before, dry_run)
        verb = "Would delete" if dry_run else "Deleted"
        self.stdout.write(
            f"{verb} what {counts[_RUNS]} run(s) stored: "
            f"{counts[StoredSnapshot.__name__]} snapshot(s), "
            f"{counts[StoredStepEvent.__name__]} step event(s), "
            f"{counts[StoredToolEffect.__name__]} tool effect(s)."
        )
        self.stdout.write(f"{verb} {receipts} memory receipt(s).")


def _idle_candidates(before: datetime) -> list[tuple[str, str | None, str | None]]:
    """The owner and thread of old rows, or the run where they name no thread; ``_prune`` decides"""
    found: set[tuple[str, str | None, str | None]] = set()
    for model, at in _TIMES:
        rows = model._default_manager.using(router.db_for_write(model)).order_by()
        threads = rows.filter(conversation_id__isnull=False).values_list(
            "owner_id", "conversation_id"
        )
        idle = threads.annotate(last=Max(at)).filter(last__lt=before)
        found |= {(owner_id, thread_id, None) for owner_id, thread_id, _ in idle}
        runs = rows.filter(conversation_id__isnull=True).values_list("owner_id", "run_id")
        idle = runs.annotate(last=Max(at)).filter(last__lt=before)
        found |= {(owner_id, None, run_id) for owner_id, run_id, _ in idle}
    return sorted(found, key=lambda unit: tuple(part or "" for part in unit))


def _prune(
    owner_id: str, thread_id: str | None, run_id: str | None, before: datetime, dry_run: bool
) -> Counter[str]:
    """Checks again under the lock a claim takes; a step written without one is newer, and stays."""
    named = {} if run_id is None else {"run_id": run_id}
    with transaction.atomic(using=router.db_for_write(StoredRun)):
        if not dry_run:
            if thread_id is None:
                runs = owner_rows(StoredRun, owner_id).filter(conversation_id=None, **named)
                runs.update(started_at=F("started_at"))
            else:
                lock_thread(thread_id, owner_id)
        run_ids = run_ids_in(step_rows(owner_id, thread_id, **named))
        if _in_use(owner_id, thread_id, run_ids, before):
            return Counter()
        counts = delete_steps(run_ids, owner_id, thread_id, before=before, dry_run=dry_run)
        if thread_id is not None and not dry_run:
            _end_settled_wait(owner_id, thread_id)
    counts[_RUNS] = len(run_ids)
    return counts


def _end_settled_wait(owner_id: str, thread_id: str) -> None:
    """A settled wait can be claimed once; with its runs gone there is nothing to resume."""
    rows = owner_rows(StoredThreadRun, owner_id).filter(thread_id=thread_id)
    rows.filter(status=ThreadRunStatus.IDLE).update(waiting=None)


def _in_use(owner_id: str, thread_id: str | None, run_ids: list[str], before: datetime) -> bool:
    return (thread_id is not None and _thread_in_use(owner_id, thread_id, before)) or any(
        _runs_in_use(owner_id, thread_id, batch, before) for batch in _batches(run_ids)
    )


def _thread_in_use(owner_id: str, thread_id: str, before: datetime) -> bool:
    now = timezone.now()
    threads = owner_rows(StoredThreadRun, owner_id).filter(thread_id=thread_id)
    held = thread_waits(now) | Q(lease_expires_at__gte=now) | Q(updated_at__gte=before)
    logs = owner_rows(StoredRunLog, owner_id).filter(thread_id=thread_id)
    queued = owner_rows(StoredInboundMessage, owner_id).filter(thread_id=thread_id)
    return (
        threads.filter(held).exists()
        or logs.filter(updated_at__gte=before).exists()
        or queued.filter(created_at__gte=before).exists()
        or saved_conversations(thread_id, owner_id).filter(updated_at__gte=before).exists()
    )


def _runs_in_use(owner_id: str, thread_id: str | None, batch: list[str], before: datetime) -> bool:
    """Whether a run wrote since ``before``, or one is running a call that it asked approval for."""
    effects = owner_rows(StoredToolEffect, owner_id).filter(run_id__in=batch)
    claims = owner_rows(StoredApprovalClaim, owner_id).filter(run_id__in=batch, settled_at=None)
    return (
        any(
            owner_rows(model, owner_id)
            .filter(conversation_id=thread_id, run_id__in=batch, **{f"{at}__gte": before})
            .exists()
            for model, at in _TIMES
        )
        or effects.filter(Q(started_at__gte=before) | Q(ended_at__gte=before)).exists()
        or claims.filter(lease_expires_at__gte=timezone.now()).exists()
    )


def _batches(run_ids: list[str]) -> Iterator[list[str]]:
    for start in range(0, len(run_ids), RUN_BATCH):
        yield run_ids[start : start + RUN_BATCH]


def _prune_receipts(before: datetime, dry_run: bool) -> int:
    rows = StoredMemoryOperation.objects.using(router.db_for_write(StoredMemoryOperation))
    old = rows.filter(created_at__lt=before)
    if dry_run:
        return old.count()
    deleted = 0
    while pks := list(old.values_list("pk", flat=True)[:RUN_BATCH]):
        deleted += rows.filter(pk__in=pks).delete()[0]
    return deleted


__all__ = ["Command"]
