from __future__ import annotations

import hashlib
from datetime import timedelta
from typing import cast

from asgiref.sync import sync_to_async
from django.db import IntegrityError, router, transaction
from django.db.models import Max, QuerySet
from django.db.models.functions import Left
from django.http import HttpRequest
from django.utils import timezone
from pydantic_ai.messages import ModelMessagesTypeAdapter
from pydantic_ai_harness.step_persistence import (
    ContinuableSnapshot,
    EventKind,
    RunRecord,
    SnapshotState,
    StepEvent,
    ToolEffectRecord,
    ToolEffectStatus,
)

from django_spec_agents.contrib.store.models import (
    StoredApprovalClaim,
    StoredRun,
    StoredSnapshot,
    StoredSnapshotKey,
    StoredStepEvent,
    StoredToolEffect,
)
from django_spec_agents.contrib.store.superseded_snapshots import superseded_snapshots
from django_spec_agents.contrib.store.types.listed_run import ListedRun
from django_spec_agents.contrib.store.utils import check_column_widths, owner_or_none


class DefaultStepStore:
    """A durable, owner-scoped ``StepStore`` over the reference models.

    The database equivalent of the harness's own ``SqliteStepStore`` /
    ``FileStepStore``. It structurally satisfies ``pydantic-ai-harness``'s
    ``StepStore`` protocol — that protocol is upstream's, not this package's —
    while partitioning every row by the resolved owner, so one user can never
    read or resume another's runs even by guessing a ``run_id``. The owner is
    entirely ours; no harness record carries one.

    **Built per request**, unlike a ``ConversationStore`` singleton whose methods
    each take a request: the protocol's methods carry none, so the request is
    bound at construction. Owner resolution runs inside each ``sync_to_async``
    hop, because it may create a session row for the anonymous bucket and must
    stay off the event loop.

    **An anonymous request degrades rather than crashing.** With no owner and
    ``allow_anonymous`` off, every write no-ops and every read returns empty: the
    capability's hooks fire mid-run, so refusing by raising would abort the run,
    and an anonymous visitor has no durable identity to resume under anyway. Pair
    the store with an authenticated mount for it to persist.

    **A saved snapshot supersedes the run's earlier ones** in the same transaction: a
    complete one leaves the run's only row, an interrupted one replaces earlier interrupted
    rows and keeps the newest complete one, so no ``latest_snapshot`` read changes. The
    table holds a run's resume point, not its history, and each save is still written in
    full: this saves disk, not write volume.

    **A write sent twice is stored once.** An event or a snapshot whose ``idempotency_key`` its
    run already stored is dropped, a superseded snapshot's too, and so is a run registered
    again with its ``registration_id``. Another registration of that run is a ``ValueError``.
    With no key, each write counts.

    **It hands an approval to one run**, as an
    [`ApprovalClaiming`][django_spec_agents.ApprovalClaiming] store. The claim is a
    ``StoredApprovalClaim`` row, so deleting tool effects frees no approval. An anonymous
    request that records nothing is answered ``True`` by each of its methods, so its approval
    still runs, and two sent at the same moment both do.

    Add ``"django_spec_agents.contrib.store"`` to ``INSTALLED_APPS`` and run
    ``migrate`` for the backing tables. Requires the
    ``django-spec-agents[harness]`` extra.
    """

    def __init__(self, request: HttpRequest, *, allow_anonymous: bool = False) -> None:
        """Pass ``allow_anonymous`` explicitly: this substrate reads no Django settings."""
        self._request = request
        self._allow_anonymous: bool = allow_anonymous

    def check_identifiers(
        self,
        *,
        run_id: str | None = None,
        conversation_id: str | None = None,
        parent_run_id: str | None = None,
        tool_call_id: str | None = None,
    ) -> None:
        """Raise ``IdentifierTooLongError`` for an id a column of this store cannot hold.

        Each id is checked against every model that keeps it. It resolves no owner
        and writes nothing, so a transport can refuse the id before it starts a run;
        ``preflight_identifiers`` calls it.
        """
        ids = {
            "run_id": run_id,
            "conversation_id": conversation_id,
            "parent_run_id": parent_run_id,
            "tool_call_id": tool_call_id,
        }
        for model in (
            StoredRun,
            StoredStepEvent,
            StoredSnapshot,
            StoredSnapshotKey,
            StoredToolEffect,
            StoredApprovalClaim,
        ):
            kept = {field.name for field in model._meta.get_fields()}
            check_column_widths(model, **{name: ids[name] for name in ids if name in kept})

    # -- Runs -----------------------------------------------------------------

    async def register_run(self, record: RunRecord) -> None:
        await sync_to_async(self._register_run)(record)

    async def get_run(self, *, run_id: str) -> RunRecord | None:
        return await sync_to_async(self._get_run)(run_id)

    async def list_runs(
        self,
        *,
        parent_run_id: str | None = None,
        conversation_id: str | None = None,
    ) -> list[RunRecord]:
        """The owner's runs by ``started_at``, **oldest first** — a contract, not a default.

        ``StepStore.list_runs`` documents ascending order and tells callers they
        may take the most recent run with ``[-1]``, so answering newest-first
        would quietly hand upstream's own idiom the wrong run. Presenting recent
        runs first is a reading order, and belongs where the list is rendered.
        """
        return await sync_to_async(self._list_runs)(parent_run_id, conversation_id)

    async def list_newest_runs(self, *, limit: int, run_id_prefix: str = "") -> list[ListedRun]:
        """The owner's ``limit`` newest runs, **newest first**, each with its resume point.

        Not in harness's ``StepStore``: a store may leave it out, so a caller checks
        ``callable(getattr(store, "list_newest_runs", None))`` and reads ``list_runs``
        instead. It takes two queries and returns at most two rows a run. ``run_id_prefix``
        is matched as written, case included, before the limit applies; with one that few runs
        have, the database searches all of the owner's. ``limit`` is a count, so ``0``
        answers no run.
        """
        return await sync_to_async(self._list_newest_runs)(limit, run_id_prefix)

    # -- Events ---------------------------------------------------------------

    async def append_event(self, event: StepEvent) -> None:
        await sync_to_async(self._append_event)(event)

    async def list_events(self, *, run_id: str) -> list[StepEvent]:
        return await sync_to_async(self._list_events)(run_id)

    async def save_snapshot(self, snapshot: ContinuableSnapshot) -> None:
        await sync_to_async(self._save_snapshot)(snapshot)

    async def latest_snapshot(
        self, *, run_id: str, include_interrupted: bool = False
    ) -> ContinuableSnapshot | None:
        return await sync_to_async(self._latest_snapshot)(run_id, include_interrupted)

    async def record_tool_effect(self, record: ToolEffectRecord) -> None:
        await sync_to_async(self._record_tool_effect)(record)

    async def get_tool_effect(self, *, run_id: str, tool_call_id: str) -> ToolEffectRecord | None:
        return await sync_to_async(self._get_tool_effect)(run_id, tool_call_id)

    async def list_unresolved_tool_effects(self, *, run_id: str) -> list[ToolEffectRecord]:
        return await sync_to_async(self._list_unresolved_tool_effects)(run_id)

    # -- Approval claims ------------------------------------------------------

    async def claim_approval(
        self, *, run_id: str, tool_call_id: str, claimed_by: str, lease: timedelta
    ) -> bool:
        return await sync_to_async(self._claim_approval)(run_id, tool_call_id, claimed_by, lease)

    async def release_approval(self, *, run_id: str, tool_call_id: str, claimed_by: str) -> bool:
        return await sync_to_async(self._release_approval)(run_id, tool_call_id, claimed_by)

    async def settle_approval(self, *, run_id: str, tool_call_id: str, claimed_by: str) -> bool:
        return await sync_to_async(self._settle_approval)(run_id, tool_call_id, claimed_by)

    async def reopen_approval(self, *, run_id: str, tool_call_id: str, claimed_by: str) -> bool:
        return await sync_to_async(self._reopen_approval)(run_id, tool_call_id, claimed_by)

    def _owner(self) -> str | None:
        """The resolved owner id, or ``None`` when an anonymous request is refused."""
        return owner_or_none(self._request, allow_anonymous=self._allow_anonymous)

    def _register_run(self, record: RunRecord) -> None:
        owner = self._owner()
        if owner is None:
            return
        check_column_widths(
            StoredRun,
            owner_id=owner,
            run_id=record.run_id,
            conversation_id=record.conversation_id,
            parent_run_id=record.parent_run_id,
        )
        fields = {
            "conversation_id": record.conversation_id,
            "parent_run_id": record.parent_run_id,
            "agent_name": record.agent_name,
            "metadata": dict(record.metadata),
            "started_at": record.started_at,
        }
        if record.registration_id is None:
            StoredRun.objects.update_or_create(
                owner_id=owner, run_id=record.run_id, defaults=fields
            )
            return
        fields["registration_id"] = record.registration_id
        row, _ = StoredRun.objects.get_or_create(
            owner_id=owner, run_id=record.run_id, defaults=fields
        )
        if row.registration_id != record.registration_id:
            raise ValueError(f"run_id {record.run_id!r} is already in the store")

    def _get_run(self, run_id: str) -> RunRecord | None:
        owner = self._owner()
        if owner is None:
            return None
        row = StoredRun.objects.filter(owner_id=owner, run_id=run_id).first()
        return None if row is None else self._run_from_row(row)

    def _list_runs(self, parent_run_id: str | None, conversation_id: str | None) -> list[RunRecord]:
        owner = self._owner()
        if owner is None:
            return []
        rows = StoredRun.objects.filter(owner_id=owner)
        if parent_run_id is not None:
            rows = rows.filter(parent_run_id=parent_run_id)
        if conversation_id is not None:
            rows = rows.filter(conversation_id=conversation_id)
        return [self._run_from_row(row) for row in rows.order_by("started_at")]

    def _list_newest_runs(self, limit: int, run_id_prefix: str) -> list[ListedRun]:
        owner = self._owner()
        if owner is None:
            return []
        rows = StoredRun.objects.filter(owner_id=owner)
        if run_id_prefix:
            # Not startswith: SQLite's ignores case, so a scope would match its other spellings.
            head = Left("run_id", len(run_id_prefix))
            rows = rows.alias(head=head).filter(head=run_id_prefix)
        records = [self._run_from_row(row) for row in rows.order_by("-started_at", "-id")[:limit]]
        snapshots = self._complete_snapshots(owner, [record.run_id for record in records])
        return [ListedRun(record, snapshots.get(record.run_id)) for record in records]

    def _complete_snapshots(self, owner: str, run_ids: list[str]) -> dict[str, ContinuableSnapshot]:
        """Each run's newest complete snapshot: a run saved before the store pruned has several."""
        complete = StoredSnapshot.objects.filter(
            owner_id=owner, run_id__in=run_ids, state="complete"
        )
        newest = complete.values("run_id").annotate(newest=Max("id")).values("newest")
        rows = StoredSnapshot.objects.filter(pk__in=newest)
        return {row.run_id: self._snapshot_from_row(row) for row in rows}

    def _append_event(self, event: StepEvent) -> None:
        owner = self._owner()
        if owner is None:
            return
        check_column_widths(
            StoredStepEvent,
            owner_id=owner,
            run_id=event.run_id,
            conversation_id=event.conversation_id,
            parent_run_id=event.parent_run_id,
            tool_call_id=event.tool_call_id,
        )
        key = event.idempotency_key
        row = StoredStepEvent(
            owner_id=owner,
            run_id=event.run_id,
            kind=event.kind,
            step_index=event.step_index,
            timestamp=event.timestamp,
            conversation_id=event.conversation_id,
            parent_run_id=event.parent_run_id,
            agent_name=event.agent_name,
            tool_call_id=event.tool_call_id,
            tool_name=event.tool_name,
            error=event.error,
            metadata=dict(event.metadata),
            idempotency_key=key,
            idempotency_digest=None if key is None else _digest(key),
        )
        if key is None:
            row.save()
        else:
            _insert_once(row)

    def _list_events(self, run_id: str) -> list[StepEvent]:
        owner = self._owner()
        if owner is None:
            return []
        rows = StoredStepEvent.objects.filter(owner_id=owner, run_id=run_id).order_by("id")
        return [self._event_from_row(row) for row in rows]

    def _save_snapshot(self, snapshot: ContinuableSnapshot) -> None:
        owner = self._owner()
        if owner is None:
            return
        check_column_widths(
            StoredSnapshot,
            owner_id=owner,
            run_id=snapshot.run_id,
            conversation_id=snapshot.conversation_id,
            parent_run_id=snapshot.parent_run_id,
        )
        key = snapshot.idempotency_key
        with transaction.atomic(using=router.db_for_write(StoredSnapshot)):
            if key is not None and not _insert_once(
                StoredSnapshotKey(
                    owner_id=owner, run_id=snapshot.run_id, idempotency_digest=_digest(key)
                )
            ):
                return
            StoredSnapshot.objects.create(
                owner_id=owner,
                run_id=snapshot.run_id,
                step_index=snapshot.step_index,
                messages=ModelMessagesTypeAdapter.dump_python(snapshot.messages, mode="json"),
                conversation_id=snapshot.conversation_id,
                parent_run_id=snapshot.parent_run_id,
                agent_name=snapshot.agent_name,
                timestamp=snapshot.timestamp,
                state=snapshot.state,
                idempotency_key=key,
            )
            run_rows = StoredSnapshot.objects.filter(owner_id=owner, run_id=snapshot.run_id)
            superseded = superseded_snapshots(run_rows).values("pk")
            StoredSnapshot.objects.filter(pk__in=superseded).only("pk").delete()

    def _latest_snapshot(
        self, run_id: str, include_interrupted: bool = False
    ) -> ContinuableSnapshot | None:
        owner = self._owner()
        if owner is None:
            return None
        # Newest by insertion (largest pk), not by ``step_index``, then filtered by state.
        rows = StoredSnapshot.objects.filter(owner_id=owner, run_id=run_id).order_by("-id")
        if not include_interrupted:
            rows = rows.filter(state="complete")
        row = rows.first()
        return None if row is None else self._snapshot_from_row(row)

    def _record_tool_effect(self, record: ToolEffectRecord) -> None:
        owner = self._owner()
        if owner is None:
            return
        check_column_widths(
            StoredToolEffect,
            owner_id=owner,
            run_id=record.run_id,
            tool_call_id=record.tool_call_id,
        )
        StoredToolEffect.objects.update_or_create(
            owner_id=owner,
            run_id=record.run_id,
            tool_call_id=record.tool_call_id,
            defaults={
                "tool_name": record.tool_name,
                "status": record.status,
                "started_at": record.started_at,
                "ended_at": record.ended_at,
                "idempotency_key": record.idempotency_key,
                "effect_summary": record.effect_summary,
            },
        )

    def _get_tool_effect(self, run_id: str, tool_call_id: str) -> ToolEffectRecord | None:
        owner = self._owner()
        if owner is None:
            return None
        row = StoredToolEffect.objects.filter(
            owner_id=owner, run_id=run_id, tool_call_id=tool_call_id
        ).first()
        return None if row is None else self._tool_effect_from_row(row)

    def _list_unresolved_tool_effects(self, run_id: str) -> list[ToolEffectRecord]:
        owner = self._owner()
        if owner is None:
            return []
        rows = StoredToolEffect.objects.filter(
            owner_id=owner, run_id=run_id, status="started"
        ).order_by("id")
        return [self._tool_effect_from_row(row) for row in rows]

    def _claim_approval(
        self, run_id: str, tool_call_id: str, claimed_by: str, lease: timedelta
    ) -> bool:
        owner = self._owner()
        if owner is None:
            return True
        check_column_widths(StoredApprovalClaim, owner_id=owner, run_id=run_id)
        # A digest fits any id, but the call's own effect could not be recorded.
        check_column_widths(StoredToolEffect, tool_call_id=tool_call_id)
        now = timezone.now()
        held = {"claimed_by": claimed_by, "claimed_at": now, "lease_expires_at": now + lease}
        StoredApprovalClaim.objects.get_or_create(
            owner_id=owner, run_id=run_id, tool_call_digest=_digest(tool_call_id), defaults=held
        )
        claims = _claims(owner, run_id, tool_call_id).filter(settled_at=None)
        if claims.filter(claimed_by=claimed_by).update(lease_expires_at=now + lease):
            return True
        return bool(claims.filter(lease_expires_at__lt=now).update(**held))

    def _release_approval(self, run_id: str, tool_call_id: str, claimed_by: str) -> bool:
        owner = self._owner()
        if owner is None:
            return True
        claims = _claims(owner, run_id, tool_call_id).filter(settled_at=None)
        released, _ = claims.filter(claimed_by=claimed_by).delete()
        return bool(released)

    def _settle_approval(self, run_id: str, tool_call_id: str, claimed_by: str) -> bool:
        owner = self._owner()
        if owner is None:
            return True
        claims = _claims(owner, run_id, tool_call_id).filter(claimed_by=claimed_by)
        return bool(claims.update(settled_at=timezone.now()))

    def _reopen_approval(self, run_id: str, tool_call_id: str, claimed_by: str) -> bool:
        owner = self._owner()
        if owner is None:
            return True
        # Settled or not: a settle still being written finds no row of this run's to change.
        claims = _claims(owner, run_id, tool_call_id).filter(claimed_by=claimed_by)
        reopened, _ = claims.delete()
        return bool(reopened)

    @staticmethod
    def _run_from_row(row: StoredRun) -> RunRecord:
        return RunRecord(
            run_id=row.run_id,
            conversation_id=row.conversation_id,
            parent_run_id=row.parent_run_id,
            agent_name=row.agent_name,
            metadata=dict(row.metadata),
            started_at=row.started_at,
            registration_id=row.registration_id,
        )

    @staticmethod
    def _snapshot_from_row(row: StoredSnapshot) -> ContinuableSnapshot:
        return ContinuableSnapshot(
            run_id=row.run_id,
            step_index=row.step_index,
            messages=ModelMessagesTypeAdapter.validate_python(row.messages),
            conversation_id=row.conversation_id,
            parent_run_id=row.parent_run_id,
            agent_name=row.agent_name,
            timestamp=row.timestamp,
            state=cast("SnapshotState", row.state),
            idempotency_key=row.idempotency_key,
        )

    @staticmethod
    def _event_from_row(row: StoredStepEvent) -> StepEvent:
        # ``kind`` came from the ``EventKind`` literal set, so it is cast, not re-validated.
        return StepEvent(
            run_id=row.run_id,
            kind=cast("EventKind", row.kind),
            step_index=row.step_index,
            timestamp=row.timestamp,
            conversation_id=row.conversation_id,
            parent_run_id=row.parent_run_id,
            agent_name=row.agent_name,
            tool_call_id=row.tool_call_id,
            tool_name=row.tool_name,
            error=row.error,
            metadata=dict(row.metadata),
            idempotency_key=row.idempotency_key,
        )

    @staticmethod
    def _tool_effect_from_row(row: StoredToolEffect) -> ToolEffectRecord:
        return ToolEffectRecord(
            tool_call_id=row.tool_call_id,
            tool_name=row.tool_name,
            run_id=row.run_id,
            status=cast("ToolEffectStatus", row.status),
            started_at=row.started_at,
            ended_at=row.ended_at,
            idempotency_key=row.idempotency_key,
            effect_summary=row.effect_summary,
        )


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _insert_once(row: StoredStepEvent | StoredSnapshotKey) -> bool:
    # Not ``get_or_create``: SQLite can refuse a write after a read in one transaction.
    model = type(row)
    database = router.db_for_write(model)
    try:
        with transaction.atomic(using=database):
            row.save(using=database, force_insert=True)
    except IntegrityError:
        repeated = model._default_manager.using(database).filter(
            owner_id=row.owner_id, run_id=row.run_id, idempotency_digest=row.idempotency_digest
        )
        if not repeated.exists():
            raise
        return False
    return True


def _claims(owner: str, run_id: str, tool_call_id: str) -> QuerySet[StoredApprovalClaim]:
    return StoredApprovalClaim.objects.filter(
        owner_id=owner, run_id=run_id, tool_call_digest=_digest(tool_call_id)
    )


__all__ = ["DefaultStepStore"]
