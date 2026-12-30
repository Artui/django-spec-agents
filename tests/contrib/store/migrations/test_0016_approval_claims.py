from __future__ import annotations

import contextlib
import hashlib
import importlib
import threading
import time
from collections.abc import Callable, Iterator
from datetime import timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from asgiref.sync import async_to_sync
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.utils import timezone

from django_spec_agents.contrib.store.default_step_store import DefaultStepStore
from django_spec_agents.contrib.store.models import StoredApprovalClaim, StoredToolEffect
from tests.request_helpers import authed_request

migration = importlib.import_module(
    "django_spec_agents.contrib.store.migrations.0016_approval_claims"
)
LABEL = "django_spec_agents_store"
BEFORE = "0015_widget_attachment"
AFTER = "0016_approval_claims"

LEASE = timedelta(minutes=10)
LAPSED = timedelta(seconds=-1)

pytestmark = pytest.mark.django_db(transaction=True)


def _migrate(target: str) -> None:
    MigrationExecutor(connection).migrate([(LABEL, target)])


def _effects(at: str = BEFORE) -> Any:
    state = MigrationExecutor(connection).loader.project_state((LABEL, at))
    return state.apps.get_model(LABEL, "StoredToolEffect").objects


@pytest.fixture(autouse=True)
def before() -> Iterator[None]:
    try:
        _migrate(BEFORE)
        yield
    finally:
        _migrate(MigrationExecutor(connection).loader.graph.leaf_nodes(LABEL)[0][1])


class _OldWorker:
    """What 0.76.0's ``DefaultStepStore`` runs for the approval of ``call``."""

    def __init__(self, run_id: str) -> None:
        self._run_id = run_id

    def claim(self, call: str = "c1", *, lease: timedelta = LEASE) -> bool:
        now = timezone.now()
        held = {"idempotency_key": self._run_id, "started_at": now, "ended_at": now + lease}
        _effects().get_or_create(**self._key(call), defaults={**held, "status": "approval_claimed"})
        claims = _effects().filter(**self._key(call), status="approval_claimed")
        if claims.filter(idempotency_key=self._run_id).update(ended_at=now + lease):
            return True
        return bool(claims.filter(ended_at__lt=now).update(**held))

    def settle(self, call: str = "c1") -> bool:
        claims = _effects().filter(**self._key(call), idempotency_key=self._run_id)
        return bool(claims.update(status="approval_settled", ended_at=timezone.now()))

    def release(self, call: str = "c1") -> bool:
        claims = _effects().filter(**self._key(call), status="approval_claimed")
        return bool(claims.filter(idempotency_key=self._run_id).delete()[0])

    def reopen(self, call: str = "c1") -> bool:
        claims = _effects().filter(**self._key(call), idempotency_key=self._run_id)
        return bool(claims.delete()[0])

    @staticmethod
    def _key(call: str) -> dict[str, str]:
        key = f"approval:{hashlib.sha256(call.encode()).hexdigest()}"
        return {"owner_id": "7", "run_id": "asked", "tool_call_id": key}


class _NewWorker:
    def __init__(self, run_id: str) -> None:
        self._run_id = run_id

    def claim(self, call: str = "c1", *, lease: timedelta = LEASE) -> bool:
        return self._answer("claim_approval", call, lease=lease)

    def settle(self, call: str = "c1") -> bool:
        return self._answer("settle_approval", call)

    def _answer(self, method: str, call: str, **more: timedelta) -> bool:
        store = DefaultStepStore(authed_request("7"))
        approval = {"run_id": "asked", "tool_call_id": call, "claimed_by": self._run_id}
        return async_to_sync(getattr(store, method))(**approval, **more)


_Worker = type[_OldWorker] | type[_NewWorker]


def _in_both_states(worker: _OldWorker | _NewWorker) -> None:
    """``worker`` holds a claim that is live, lapsed, settled, and settled after it lapsed."""
    for call, lease in {"live": LEASE, "lapsed": LAPSED, "settled": LEASE, "late": LAPSED}.items():
        assert worker.claim(call, lease=lease) is True
    assert [worker.settle(call) for call in ("settled", "late")] == [True, True]


def _record_effects() -> list[dict[str, Any]]:
    """Real effects, one of which has a call id that reads like a claim's."""
    now = timezone.now()
    for call, status in {"c1": "started", "c2": "failed", "approval:x": "completed"}.items():
        _effects().create(
            owner_id="7",
            run_id="asked",
            tool_call_id=call,
            tool_name="pay",
            status=status,
            started_at=now,
            ended_at=now,
            idempotency_key="key",
            effect_summary="paid",
        )
    return list(_effects().order_by("id").values())


def test_a_claim_from_before_the_upgrade_still_lets_no_second_run_have_the_approval() -> None:
    _in_both_states(_OldWorker("old"))

    _migrate(AFTER)

    calls = ("live", "settled", "late", "lapsed")
    assert [_NewWorker("new").claim(call) for call in calls] == [False, False, False, True]
    assert [_NewWorker("third").claim(call) for call in calls] == [False] * 4
    assert [_NewWorker("old").claim(call) for call in calls] == [True, False, False, False]
    assert _NewWorker("old").settle("live") is True


def test_the_move_keeps_every_time_and_holder_and_leaves_the_real_effects_alone() -> None:
    effects = _record_effects()
    _in_both_states(_OldWorker("old"))
    claims = {row.tool_call_id: row for row in _effects().filter(status__startswith="approval_")}
    assert len(claims) == 4

    _migrate(AFTER)

    assert list(_effects().order_by("id").values()) == effects
    moved = StoredApprovalClaim.objects.all()
    assert {f"approval:{row.tool_call_digest}" for row in moved} == set(claims)
    for row in moved:
        was = claims[f"approval:{row.tool_call_digest}"]
        assert (row.owner_id, row.run_id, row.claimed_by) == ("7", "asked", "old")
        assert (row.claimed_at, row.lease_expires_at) == (was.started_at, was.ended_at)
        assert row.settled_at == (was.ended_at if was.status == "approval_settled" else None)


def test_going_back_hands_the_claims_to_the_old_release_and_leaves_the_effects_alone() -> None:
    effects = _record_effects()
    _migrate(AFTER)
    _in_both_states(_NewWorker("new"))
    settled = StoredApprovalClaim.objects.exclude(settled_at=None)
    settled_at = set(settled.values_list("settled_at", flat=True))

    _migrate(BEFORE)

    assert list(_effects().exclude(status__startswith="approval_").order_by("id").values()) == (
        effects
    )
    ended = _effects().filter(status="approval_settled").values_list("ended_at", flat=True)
    assert set(ended) == settled_at
    calls = ("live", "settled", "late", "lapsed")
    assert [_OldWorker("old").claim(call) for call in calls] == [False, False, False, True]
    assert [_OldWorker("new").claim(call) for call in calls] == [True, False, False, False]


def test_going_back_and_forward_again_changes_no_claim() -> None:
    _in_both_states(_OldWorker("old"))
    fields = ("tool_call_id", "status", "started_at", "ended_at", "idempotency_key", "tool_name")
    before = set(_effects().values_list(*fields))

    _migrate(AFTER)
    _migrate(BEFORE)

    assert set(_effects().values_list(*fields)) == before


@pytest.mark.parametrize("taken", [False, True], ids=["free", "taken"])
def test_an_old_worker_can_claim_nothing_once_the_claims_have_moved(taken: bool) -> None:
    _migrate(AFTER)
    if taken:
        assert _NewWorker("new").claim() is True

    with pytest.raises(IntegrityError, match="django_spec_agents_tool_effect_is_no_approval_claim"):
        _OldWorker("old").claim()

    assert not StoredToolEffect.objects.exists()
    assert _NewWorker("other").claim() is not taken


def test_an_old_worker_whose_claim_moved_is_told_not_to_run_the_call() -> None:
    assert _OldWorker("old").claim() is True
    _migrate(AFTER)

    assert _OldWorker("old").settle() is False
    assert _OldWorker("old").release() is False

    assert _NewWorker("new").claim() is False
    StoredApprovalClaim.objects.update(lease_expires_at=timezone.now() + LAPSED)
    assert _NewWorker("new").claim() is True


def test_an_old_worker_cannot_reopen_what_it_settled_before_the_move() -> None:
    assert _OldWorker("old").claim() is True
    assert _OldWorker("old").settle() is True
    _migrate(AFTER)

    assert _OldWorker("old").reopen() is False

    assert _NewWorker("new").claim() is False
    StoredApprovalClaim.objects.filter(run_id="asked", claimed_by="old").delete()
    assert _NewWorker("new").claim() is True


def test_an_old_worker_still_records_its_tool_effects() -> None:
    _migrate(AFTER)

    recorded = _record_effects()

    assert [effect["status"] for effect in recorded] == ["started", "failed", "completed"]


@pytest.mark.parametrize(
    ("vendor", "ran"),
    [
        ("postgresql", [f'LOCK TABLE "{LABEL}_storedtooleffect" IN ACCESS EXCLUSIVE MODE']),
        ("sqlite", []),
    ],
)
def test_the_table_is_locked_only_where_other_writers_go_on(vendor: str, ran: list[str]) -> None:
    executed: list[str] = []
    editor = SimpleNamespace(
        connection=SimpleNamespace(vendor=vendor),
        quote_name=connection.ops.quote_name,
        execute=executed.append,
    )

    migration._lock(editor, StoredToolEffect)

    assert executed == ran


@pytest.mark.skipif(connection.vendor != "postgresql", reason="SQLite serialises its writers")
@pytest.mark.parametrize("under_way", ["claim", "settle"])
@pytest.mark.parametrize(
    ("start", "end", "writer", "reader"),
    [(BEFORE, AFTER, _OldWorker, _NewWorker), (AFTER, BEFORE, _NewWorker, _OldWorker)],
    ids=["forward", "back"],
)
def test_the_move_waits_for_a_write_under_way_and_takes_it_along(
    under_way: str, start: str, end: str, writer: _Worker, reader: _Worker
) -> None:
    _migrate(start)
    if under_way == "settle":
        assert writer("first").claim(lease=LAPSED) is True
    write: Callable[[], bool] = getattr(writer("first"), under_way)
    written, waited = threading.Event(), []

    def write_and_hold() -> None:
        with contextlib.closing(connection), transaction.atomic(), connection.cursor() as cursor:
            write()
            written.set()
            give_up = time.monotonic() + 10
            while not waited and time.monotonic() < give_up:
                cursor.execute("SELECT 1 FROM pg_locks WHERE NOT granted")
                waited.extend(cursor.fetchall())

    holder = threading.Thread(target=write_and_hold)
    holder.start()
    assert written.wait(timeout=30)
    _migrate(end)
    holder.join()

    assert waited, "the move did not wait for the write"
    assert reader("second").claim() is False
