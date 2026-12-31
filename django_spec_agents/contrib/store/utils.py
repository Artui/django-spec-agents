from __future__ import annotations

import hashlib
import json
from collections import Counter
from collections.abc import Collection, Iterable
from datetime import datetime, timedelta
from typing import Any, cast

from django.apps import apps
from django.core.files.base import File
from django.core.management.base import CommandError
from django.db import router, transaction
from django.db.models import Exists, F, Field, Model, OuterRef, Q, QuerySet
from django.http import HttpRequest

from django_spec_agents.contrib.store.models import (
    StoredAttachment,
    StoredConversation,
    StoredInboundMessage,
    StoredRun,
    StoredRunLog,
    StoredSnapshot,
    StoredSnapshotKey,
    StoredStepEvent,
    StoredThreadRun,
    StoredToolEffect,
    WidgetAttachment,
)
from django_spec_agents.contrib.store.types.attachment_deletion import AttachmentDeletion
from django_spec_agents.persistence.anonymous_operation_error import AnonymousOperationError
from django_spec_agents.persistence.identifier_too_long_error import IdentifierTooLongError
from django_spec_agents.persistence.types.thread_ref import ThreadRef
from django_spec_agents.persistence.types.thread_run_status import ThreadRunStatus
from django_spec_agents.persistence.utils import resolve_owner_id

# 64 KiB: Django's own default read size for a ``File``.
_CHUNK_SIZE = 64 * 1024
# How many ids one statement names, below the parameter limit of every database.
RUN_BATCH = 500
# Age units, as seconds. Hours are the unit a bare number is read in.
_UNITS = {"s": 1.0, "m": 60.0, "h": 3600.0, "d": 86400.0}


def owner_or_none(request: HttpRequest, *, allow_anonymous: bool) -> str | None:
    """The resolved owner id, or ``None`` where ``resolve_owner_id`` refuses."""
    try:
        return resolve_owner_id(request, allow_anonymous=allow_anonymous)
    except AnonymousOperationError:
        return None


def check_column_widths(model: type[Model], **values: str | None) -> None:
    """Raise ``IdentifierTooLongError`` for a value longer than its column on ``model``."""
    for name, value in values.items():
        field = cast("Field[Any, Any]", model._meta.get_field(name))
        limit = cast("int", field.max_length)
        if value is not None and len(value) > limit:
            raise IdentifierTooLongError(
                f"{name} is {len(value)} characters, over its {limit}-character limit",
                field=name,
                length=len(value),
                limit=limit,
            )


def hash_file(handle: File) -> str:
    """The SHA-256 of ``handle``'s bytes, as hex, read a chunk at a time."""
    digest = hashlib.sha256()
    for chunk in handle.chunks(chunk_size=_CHUNK_SIZE):
        digest.update(chunk)
    return digest.hexdigest()


def message_digest(message: Any) -> str:
    """The SHA-256 of one message as JSON, as hex, whatever the order or the types of its keys."""
    try:
        text = json.dumps(message, sort_keys=True, separators=(",", ":"))
    except TypeError:
        text = json.dumps(json.loads(json.dumps(message)), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode()).hexdigest()


def unreferenced_attachments(
    attachments: QuerySet[StoredAttachment], *, ignoring: Iterable[int] = ()
) -> QuerySet[StoredAttachment]:
    """Narrow ``attachments`` to those no conversation and no widget link but ``ignoring`` holds."""
    links = WidgetAttachment.objects.filter(attachment=OuterRef("pk")).exclude(
        pk__in=list(ignoring)
    )
    return attachments.filter(conversations__isnull=True).exclude(Exists(links))


def orphaned_widget_links() -> list[int]:
    """The links whose widget row or model is gone, asked of each model's write database."""
    by_label: dict[str, dict[str, list[int]]] = {}
    every = WidgetAttachment.objects.using(router.db_for_write(WidgetAttachment))
    for pk, key in every.values_list("pk", "widget_key"):
        label, _, widget_pk = key.rpartition(":")
        by_label.setdefault(label, {}).setdefault(widget_pk, []).append(pk)
    orphans: list[int] = []
    for label, links in by_label.items():
        try:
            model = apps.get_model(label)
        except LookupError:
            alive: set[str] = set()
        else:
            rows = model._base_manager.using(router.db_for_write(model)).filter(pk__in=list(links))
            alive = {str(pk) for pk in rows.values_list("pk", flat=True)}
        orphans += [pk for widget_pk, pks in links.items() if widget_pk not in alive for pk in pks]
    return sorted(orphans)


def delete_unreferenced(pks: Iterable[int]) -> AttachmentDeletion:
    """Delete the rows of ``pks`` nothing refers to, locked first so a new reference waits."""
    database = router.db_for_write(StoredAttachment)
    with transaction.atomic(using=database):
        locked = list(
            StoredAttachment.objects.using(database)
            .select_for_update()
            .filter(pk__in=list(pks))
            .order_by("pk")
            .values_list("pk", flat=True)
        )
        candidates = StoredAttachment.objects.using(database).filter(pk__in=locked).order_by("pk")
        return delete_attachments(unreferenced_attachments(candidates))


def widget_key(widget: Model) -> str:
    """The ``app_label.model_name:pk`` of a widget's concrete model, its files' key."""
    concrete = cast("type[Model]", widget._meta.concrete_model)
    return f"{concrete._meta.label_lower}:{widget.pk}"


def delete_attachments(attachments: Iterable[StoredAttachment]) -> AttachmentDeletion:
    """Delete each row, and its unshared blob, on the write database wherever it was read."""
    database = router.db_for_write(StoredAttachment)
    rows = 0
    blobs = 0
    freed = 0
    for attachment in attachments:
        stored_name = attachment.file.name
        size = attachment.size
        attachment.delete(using=database)
        rows += 1
        sharing = StoredAttachment.objects.using(database).filter(file=stored_name)
        if not stored_name or sharing.exists():
            continue
        attachment.file.delete(save=False)
        blobs += 1
        freed += size
    return AttachmentDeletion(rows=rows, blobs=blobs, bytes_freed=freed)


def preview_attachment_deletion(attachments: list[StoredAttachment]) -> AttachmentDeletion:
    """What ``delete_attachments`` would remove, removing nothing."""
    sizes: dict[str, int] = {}
    for attachment in attachments:
        if attachment.file.name:
            sizes.setdefault(attachment.file.name, attachment.size)
    kept = set(
        StoredAttachment.objects.using(router.db_for_write(StoredAttachment))
        .filter(file__in=list(sizes))
        .exclude(pk__in=[attachment.pk for attachment in attachments])
        .values_list("file", flat=True)
    )
    freed = [size for name, size in sizes.items() if name not in kept]
    return AttachmentDeletion(rows=len(attachments), blobs=len(freed), bytes_freed=sum(freed))


def parse_age(value: str) -> timedelta:
    """An ``--older-than`` of ``30m`` / ``24h`` / ``7d``, or hours when the unit is left off."""
    text = value.strip().lower()
    unit = _UNITS.get(text[-1:])
    amount = text if unit is None else text[:-1]
    try:
        number = float(amount)
    except ValueError:
        raise CommandError(
            f"Could not read --older-than {value!r}. Give a number with an "
            "optional s/m/h/d unit, for example 24h."
        ) from None
    if number < 0:
        raise CommandError("--older-than must not be negative.")
    return timedelta(seconds=number * (_UNITS["h"] if unit is None else unit))


def unkey_thread(key: str) -> ThreadRef:
    """The thread a row without a ``scope`` names, its ``ScopedConversationStore`` prefix read."""
    scope, separator, thread_id = key.partition(":")
    return ThreadRef(thread_id, scope) if separator else ThreadRef(key)


def thread_waits(now: datetime) -> Q:
    """``StoredThreadRun`` rows that wait on an answer, or that a live run may put back to it."""
    return Q(status=ThreadRunStatus.WAITING) | Q(
        prior_status=ThreadRunStatus.WAITING, lease_expires_at__gte=now
    )


def stale_run_logs(now: datetime, retention: timedelta) -> QuerySet[StoredRunLog]:
    """Logs idle past ``retention``, bar a live run's, or of a thread that waits or may again."""
    live = StoredThreadRun.objects.filter(
        owner_id=OuterRef("owner_id"),
        active_run_id=OuterRef("run_id"),
        lease_expires_at__gte=now,
    )
    waiting = StoredThreadRun.objects.filter(
        thread_waits(now),
        owner_id=OuterRef("owner_id"),
        thread_id=OuterRef("thread_id"),
    )
    logs = StoredRunLog.objects.using(router.db_for_write(StoredRunLog))
    stale = logs.filter(updated_at__lt=now - retention)
    return stale.exclude(Exists(live)).exclude(Exists(waiting))


def owner_rows(model: type[Model], owner_id: str) -> QuerySet[Any]:
    """The owner's rows where they are written: a replica behind would mislead a delete."""
    manager = model._default_manager.using(router.db_for_write(model))
    return manager.filter(owner_id=owner_id)


def lock_thread(thread_id: str, owner_id: str) -> None:
    """Before any check: two deletes at once would each see the conversation of the other."""
    threads = owner_rows(StoredThreadRun, owner_id).filter(thread_id=thread_id)
    if threads.update(updated_at=F("updated_at")):
        return
    for model, thread, at in (
        (StoredRun, "conversation_id", "started_at"),
        (StoredSnapshot, "conversation_id", "timestamp"),
        (StoredStepEvent, "conversation_id", "timestamp"),
        (StoredRunLog, "thread_id", "started_at"),
        (StoredInboundMessage, "thread_id", "created_at"),
    ):
        rows = owner_rows(model, owner_id).filter(**{thread: thread_id})
        oldest = rows.order_by(at, "pk").values_list("pk", flat=True).first()
        if rows.filter(pk=oldest).update(**{at: F(at)}):
            return


def saved_conversations(thread_id: str, owner_id: str) -> QuerySet[StoredConversation]:
    """The owner's conversations a client may call ``thread_id``, in any scope or behind a key."""
    rows = owner_rows(StoredConversation, owner_id)
    keys = rows.filter(thread_id__endswith=thread_id).values_list("pk", "thread_id")
    named = [pk for pk, key in keys if thread_id in (key, unkey_thread(key).thread_id)]
    return rows.filter(pk__in=named)


def step_rows(owner_id: str, conversation_id: str | None, **named: str) -> list[QuerySet[Any]]:
    """The snapshots, events and run rows filed under a conversation, or under none."""
    return [
        owner_rows(model, owner_id).filter(conversation_id=conversation_id, **named)
        for model in (StoredSnapshot, StoredStepEvent, StoredRun)
    ]


def run_ids_in(tables: Iterable[QuerySet[Any]]) -> list[str]:
    """Not from ``StoredRun`` alone: a run that outlived a delete has later rows and no run row."""
    return sorted(
        {name for rows in tables for name in rows.values_list("run_id", flat=True).distinct()}
    )


def delete_steps(
    run_ids: Collection[str],
    owner_id: str,
    conversation_id: str | None,
    *,
    before: datetime | None = None,
    dry_run: bool = False,
) -> Counter[str]:
    """Effects and keys name no conversation, so they stay while another one has the run."""
    names = sorted(run_ids)
    counts: Counter[str] = Counter()
    for start in range(0, len(names), RUN_BATCH):
        batch = names[start : start + RUN_BATCH]
        runs = owner_rows(StoredRun, owner_id).filter(run_id__in=batch)
        moved = runs.exclude(conversation_id=conversation_id).values_list("run_id", flat=True)
        kept = list(moved)
        for rows in step_rows(owner_id, conversation_id):
            at = "started_at" if rows.model is StoredRun else "timestamp"
            old = rows.filter(run_id__in=batch)
            if before is not None:
                old = old.filter(**{f"{at}__lt": before})
            counts[rows.model.__name__] += _delete(old, dry_run)
        effects = owner_rows(StoredToolEffect, owner_id).filter(run_id__in=batch)
        effects = effects.exclude(run_id__in=kept)
        if before is not None:
            effects = effects.filter(started_at__lt=before).exclude(ended_at__gte=before)
        counts[StoredToolEffect.__name__] += _delete(effects, dry_run)
        if not dry_run:
            keys = owner_rows(StoredSnapshotKey, owner_id).filter(run_id__in=batch)
            _delete_keys(keys.exclude(run_id__in=kept))
    return counts


def _delete_keys(keys: QuerySet[StoredSnapshotKey]) -> None:
    """In one statement: a save commits a key with its snapshot, so it sees both or neither."""
    saved = StoredSnapshot.objects.filter(owner_id=OuterRef("owner_id"), run_id=OuterRef("run_id"))
    keys.exclude(Exists(saved)).delete()


def _delete(rows: QuerySet[Any], dry_run: bool) -> int:
    return rows.count() if dry_run else rows.only("pk").delete()[0]


__all__ = [
    "RUN_BATCH",
    "check_column_widths",
    "delete_attachments",
    "delete_steps",
    "delete_unreferenced",
    "hash_file",
    "lock_thread",
    "orphaned_widget_links",
    "owner_rows",
    "parse_age",
    "preview_attachment_deletion",
    "run_ids_in",
    "saved_conversations",
    "stale_run_logs",
    "step_rows",
    "thread_waits",
    "unkey_thread",
    "unreferenced_attachments",
    "widget_key",
]
