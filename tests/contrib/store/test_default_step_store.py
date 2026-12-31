from __future__ import annotations

import contextlib
import threading
import time
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from functools import partial
from typing import Any

import pytest
from asgiref.sync import async_to_sync, sync_to_async
from django.apps import apps
from django.contrib.sessions.backends.cache import SessionStore
from django.db import IntegrityError, connection, transaction
from django.db.models import Model
from django.db.models.signals import pre_delete
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from pydantic_ai.messages import (
    ModelMessagesTypeAdapter,
    ModelRequest,
    ModelResponse,
    TextPart,
    UserPromptPart,
)
from pydantic_ai_harness.step_persistence import (
    ContinuableSnapshot,
    RunRecord,
    SnapshotState,
    StepEvent,
    StepPersistence,
    StepStore,
    ToolEffectRecord,
)

from django_spec_agents.contrib.store.default_step_store import DefaultStepStore
from django_spec_agents.contrib.store.models import (
    StoredApprovalClaim,
    StoredRun,
    StoredSnapshot,
    StoredStepEvent,
    StoredToolEffect,
)
from django_spec_agents.persistence.identifier_too_long_error import IdentifierTooLongError
from django_spec_agents.persistence.types.approval_claiming import ApprovalClaiming
from tests.contrib.store.rows import at_limit, refusal, too_long
from tests.request_helpers import anonymous_request, authed_request

# transaction=True: the store writes through ``sync_to_async``, so its ORM calls
# run on a different connection than a transaction-wrapped test would roll back —
# table truncation between tests is what actually isolates them (the same reason
# the async view tests use it).
pytestmark = pytest.mark.django_db(transaction=True)

_T0 = datetime(2026, 1, 1, tzinfo=UTC)


def _store(pk: str = "7") -> DefaultStepStore:
    return DefaultStepStore(authed_request(pk))


def _messages() -> list:
    return [
        ModelRequest(parts=[UserPromptPart(content="find the bug")]),
        ModelResponse(parts=[TextPart(content="found it")]),
    ]


# -- Protocol conformance -----------------------------------------------------


def test_satisfies_the_step_store_protocol() -> None:
    assert isinstance(_store(), StepStore)


# -- Runs ---------------------------------------------------------------------


async def test_register_and_get_run_round_trips() -> None:
    record = RunRecord(
        run_id="r1",
        conversation_id="c1",
        parent_run_id="p1",
        agent_name="librarian",
        metadata={"k": "v"},
        started_at=_T0,
    )
    store = _store()
    await store.register_run(record)
    assert await store.get_run(run_id="r1") == record


async def test_get_run_missing_returns_none() -> None:
    assert await _store().get_run(run_id="absent") is None


async def test_register_run_overwrites_on_same_owner_and_run() -> None:
    store = _store()
    await store.register_run(RunRecord(run_id="r1", agent_name="first", started_at=_T0))
    await store.register_run(RunRecord(run_id="r1", agent_name="second", started_at=_T0))
    got = await store.get_run(run_id="r1")
    assert got is not None and got.agent_name == "second"
    assert await StoredRun.objects.filter(owner_id="7", run_id="r1").acount() == 1


async def test_list_runs_filters_and_orders_by_started_at() -> None:
    """Ascending ``started_at`` is the harness protocol's order, so it is asserted."""
    store = _store()
    await store.register_run(
        RunRecord(
            run_id="r3",
            conversation_id="c2",
            parent_run_id="p1",
            started_at=_T0 + timedelta(minutes=2),
        )
    )
    await store.register_run(
        RunRecord(
            run_id="r2",
            conversation_id="c1",
            parent_run_id="p2",
            started_at=_T0 + timedelta(minutes=1),
        )
    )
    await store.register_run(
        RunRecord(run_id="r1", conversation_id="c1", parent_run_id="p1", started_at=_T0)
    )

    assert [r.run_id for r in await store.list_runs()] == ["r1", "r2", "r3"]
    assert [r.run_id for r in await store.list_runs(parent_run_id="p1")] == ["r1", "r3"]
    assert [r.run_id for r in await store.list_runs(conversation_id="c1")] == ["r1", "r2"]
    assert [r.run_id for r in await store.list_runs(parent_run_id="p1", conversation_id="c1")] == [
        "r1"
    ]


# -- The newest runs ----------------------------------------------------------


async def _register(store: DefaultStepStore, *run_ids: str) -> None:
    """Runs a minute apart, the first the oldest."""
    for minute, run_id in enumerate(run_ids):
        started_at = _T0 + timedelta(minutes=minute)
        await store.register_run(
            RunRecord(run_id=run_id, conversation_id=f"c-{run_id}", started_at=started_at)
        )


async def _newest(store: DefaultStepStore, **asked: Any) -> list[str]:
    return [listed.record.run_id for listed in await store.list_newest_runs(**asked)]


async def test_the_newest_runs_come_newest_first_up_to_the_limit() -> None:
    store = _store()
    await _register(store, "r1", "r2", "r3")
    await _register(_store("8"), "theirs-1", "theirs-2", "theirs-3", "theirs-4")

    assert await _newest(store, limit=2) == ["r3", "r2"]
    assert await _newest(store, limit=10) == ["r3", "r2", "r1"]
    assert await _newest(store, limit=0) == []
    [newest] = await store.list_newest_runs(limit=1)
    assert newest.record == await store.get_run(run_id="r3")


def test_of_runs_started_at_one_moment_the_last_registered_is_newest() -> None:
    for run_id in ("r1", "r2", "r3"):
        _store()._register_run(RunRecord(run_id=run_id, started_at=_T0))

    with CaptureQueriesContext(connection) as ran:
        listed = _store()._list_newest_runs(2, "")

    assert [run.record.run_id for run in listed] == ["r3", "r2"]
    # Read off the query: an index scan happens to answer in this order without it.
    assert '"id" DESC' in ran[0]["sql"]


async def test_each_of_the_newest_runs_carries_what_latest_snapshot_answers() -> None:
    store = _store()
    await _register(store, "none", "interrupted", "both", "complete")
    await _save(store, "interrupted", 1, "interrupted")
    await _save(store, "both", 1)
    await _save(store, "both", 2, "interrupted")
    await _save(store, "complete", 3)
    await _save(_store("8"), "none", 9)

    listed = {run.record.run_id: run.snapshot for run in await store.list_newest_runs(limit=10)}

    assert {name: snapshot and snapshot.step_index for name, snapshot in listed.items()} == {
        "none": None,
        "interrupted": None,
        "both": 1,
        "complete": 3,
    }
    for run_id, snapshot in listed.items():
        assert snapshot == await store.latest_snapshot(run_id=run_id)


@pytest.mark.parametrize("runs", [3, 30])
def test_the_newest_runs_cost_the_same_however_many_the_owner_has(runs: int) -> None:
    StoredRun.objects.bulk_create(
        StoredRun(owner_id="7", run_id=f"r{n:02}", started_at=_T0 + timedelta(minutes=n))
        for n in range(runs)
    )
    # Several complete rows a run, as a release that did not prune left them.
    StoredSnapshot.objects.bulk_create(
        StoredSnapshot(owner_id="7", run_id=f"r{n:02}", step_index=step, timestamp=_T0)
        for n in range(runs)
        for step in range(4)
    )
    with CaptureQueriesContext(connection) as ran:
        listed = _store()._list_newest_runs(2, "")

    assert [run.record.run_id for run in listed] == [f"r{runs - 1:02}", f"r{runs - 2:02}"]
    assert [run.snapshot and run.snapshot.step_index for run in listed] == [3, 3]
    fetched = []
    with connection.cursor() as cursor:
        for query in ran.captured_queries:
            cursor.execute(query["sql"])
            fetched.append(len(cursor.fetchall()))
    assert fetched == [2, 2]


async def test_a_run_id_prefix_is_applied_before_the_limit() -> None:
    store = _store()
    await _register(store, "public:1", "public:2", "internal:1", "internal:2", "internal:3")
    await _save(store, "public:2", 5)
    await _save(store, "internal:3", 6)

    listed = await store.list_newest_runs(limit=2, run_id_prefix="public:")

    assert [run.record.run_id for run in listed] == ["public:2", "public:1"]
    assert [run.snapshot and run.snapshot.step_index for run in listed] == [5, None]
    assert await _newest(store, limit=2, run_id_prefix="internal:") == ["internal:3", "internal:2"]


@pytest.mark.parametrize(
    ("prefix", "other"),
    [
        pytest.param("a%:", "abc:", id="percent"),
        pytest.param("a_:", "ab:", id="underscore"),
        pytest.param("a\\:", "a:", id="backslash"),
        pytest.param("Shop:", "shop:", id="case"),
        pytest.param("shop:", "a-shop:", id="not at the start"),
    ],
)
async def test_a_run_id_prefix_is_matched_as_written(prefix: str, other: str) -> None:
    store = _store()
    await _register(store, f"{prefix}1", f"{other}1", f"{other}2")

    assert await _newest(store, limit=2, run_id_prefix=prefix) == [f"{prefix}1"]


# -- Events -------------------------------------------------------------------


async def test_append_and_list_events_in_insertion_order() -> None:
    store = _store()
    await store.append_event(StepEvent(run_id="r1", kind="run_started", step_index=0))
    await store.append_event(
        StepEvent(
            run_id="r1",
            kind="tool_call_started",
            step_index=1,
            tool_call_id="call-1",
            tool_name="search",
            metadata={"trace": "abc"},
        )
    )
    await store.append_event(
        StepEvent(run_id="r1", kind="tool_call_failed", step_index=2, error="boom")
    )

    events = await store.list_events(run_id="r1")
    assert [e.kind for e in events] == ["run_started", "tool_call_started", "tool_call_failed"]
    assert events[1].tool_call_id == "call-1"
    assert events[1].tool_name == "search"
    assert events[1].metadata == {"trace": "abc"}
    assert events[2].error == "boom"


async def test_list_events_empty_run_is_empty() -> None:
    assert await _store().list_events(run_id="absent") == []


# -- Snapshots ----------------------------------------------------------------


async def test_save_and_latest_snapshot_round_trips_messages() -> None:
    messages = _messages()
    store = _store()
    await store.save_snapshot(
        ContinuableSnapshot(run_id="r1", step_index=4, messages=messages, conversation_id="c1")
    )
    got = await store.latest_snapshot(run_id="r1")
    assert got is not None
    assert got.step_index == 4
    assert got.conversation_id == "c1"
    assert ModelMessagesTypeAdapter.dump_python(
        got.messages, mode="json"
    ) == ModelMessagesTypeAdapter.dump_python(messages, mode="json")


async def test_latest_snapshot_is_by_insertion_not_step_index() -> None:
    store = _store()
    await store.save_snapshot(ContinuableSnapshot(run_id="r1", step_index=5, messages=_messages()))
    await store.save_snapshot(ContinuableSnapshot(run_id="r1", step_index=2, messages=_messages()))
    got = await store.latest_snapshot(run_id="r1")
    # The most recently written snapshot wins even though its step_index is lower.
    assert got is not None and got.step_index == 2


async def test_latest_snapshot_missing_returns_none() -> None:
    assert await _store().latest_snapshot(run_id="absent") is None


async def test_snapshot_state_round_trips() -> None:
    store = _store()
    await store.save_snapshot(
        ContinuableSnapshot(run_id="r1", step_index=1, messages=_messages(), state="interrupted")
    )
    got = await store.latest_snapshot(run_id="r1", include_interrupted=True)
    assert got is not None and got.state == "interrupted"


async def test_interrupted_snapshots_are_skipped_by_default() -> None:
    # A mid-tool-cycle snapshot can be re-executed, so a plain resume must not land on one.
    store = _store()
    await store.save_snapshot(
        ContinuableSnapshot(run_id="r1", step_index=1, messages=_messages(), state="interrupted")
    )
    assert await store.latest_snapshot(run_id="r1") is None


async def test_newest_complete_wins_over_a_newer_interrupted() -> None:
    # The state filter applies after ordering, walking back from the newest row.
    store = _store()
    await store.save_snapshot(ContinuableSnapshot(run_id="r1", step_index=1, messages=_messages()))
    await store.save_snapshot(
        ContinuableSnapshot(run_id="r1", step_index=2, messages=_messages(), state="interrupted")
    )
    got = await store.latest_snapshot(run_id="r1")
    assert got is not None and got.step_index == 1 and got.state == "complete"

    including = await store.latest_snapshot(run_id="r1", include_interrupted=True)
    assert including is not None and including.step_index == 2


async def test_snapshots_default_to_complete() -> None:
    store = _store()
    await store.save_snapshot(ContinuableSnapshot(run_id="r1", step_index=0, messages=_messages()))
    got = await store.latest_snapshot(run_id="r1")
    assert got is not None and got.state == "complete"


def _rows(run_id: str = "r1", owner: str = "7") -> list[tuple[int, str]]:
    rows = StoredSnapshot.objects.filter(owner_id=owner, run_id=run_id).order_by("id")
    return list(rows.values_list("step_index", "state"))


async def _save(
    store: DefaultStepStore, run_id: str, step: int, state: SnapshotState = "complete"
) -> None:
    snapshot = ContinuableSnapshot(
        run_id=run_id, step_index=step, messages=_messages(), state=state
    )
    await store.save_snapshot(snapshot)


def _save_now(step: int) -> None:
    """Save a complete snapshot of run ``r1`` in this thread."""
    _store()._save_snapshot(ContinuableSnapshot(run_id="r1", step_index=step, messages=_messages()))


async def _reads(store: DefaultStepStore, run_id: str = "r1") -> tuple[int | None, int | None]:
    plain = await store.latest_snapshot(run_id=run_id)
    including = await store.latest_snapshot(run_id=run_id, include_interrupted=True)
    return (
        None if plain is None else plain.step_index,
        None if including is None else including.step_index,
    )


async def test_a_run_with_several_tool_steps_keeps_one_complete_snapshot() -> None:
    store = _store()
    for step in range(4):
        await _save(store, "r1", step)
    assert await sync_to_async(_rows)() == [(3, "complete")]
    assert await _reads(store) == (3, 3)


def test_a_snapshot_save_that_cannot_prune_stores_nothing() -> None:
    _save_now(0)

    def refuse(**kwargs: Any) -> None:
        raise RuntimeError("no delete")

    pre_delete.connect(refuse, sender=StoredSnapshot)
    try:
        with pytest.raises(RuntimeError, match="no delete"):
            _save_now(1)
    finally:
        pre_delete.disconnect(refuse, sender=StoredSnapshot)

    assert _rows() == [(0, "complete")]


def test_a_snapshot_save_reads_no_messages() -> None:
    _save_now(0)

    def listener(**kwargs: Any) -> None: ...

    pre_delete.connect(listener, sender=StoredSnapshot)
    try:
        with CaptureQueriesContext(connection) as ran:
            _save_now(1)
    finally:
        pre_delete.disconnect(listener, sender=StoredSnapshot)

    selects = [query["sql"] for query in ran if query["sql"].startswith("SELECT")]
    assert selects
    assert not any('"messages"' in sql for sql in selects)


def test_a_snapshot_save_opens_its_transaction_where_it_writes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    opened: list[str | None] = []
    atomic = transaction.atomic

    def recording(using: Any = None, **kwargs: Any) -> Any:
        opened.append(using)
        return atomic(using=using, **kwargs)

    monkeypatch.setattr(
        "django_spec_agents.contrib.store.default_step_store.transaction.atomic", recording
    )
    _save_now(0)

    assert opened[0] == "default"


async def test_a_complete_snapshot_supersedes_earlier_interrupted_ones() -> None:
    store = _store()
    await _save(store, "r1", 0, "interrupted")
    await _save(store, "r1", 1)
    assert await sync_to_async(_rows)() == [(1, "complete")]
    assert await _reads(store) == (1, 1)


async def test_an_interrupted_snapshot_keeps_the_newest_complete_and_drops_older_interrupted() -> (
    None
):
    store = _store()
    await _save(store, "r1", 0)
    await _save(store, "r1", 1, "interrupted")
    await _save(store, "r1", 2, "interrupted")
    assert await sync_to_async(_rows)() == [(0, "complete"), (2, "interrupted")]
    assert await _reads(store) == (0, 2)


async def test_an_interrupted_only_run_keeps_its_newest_row() -> None:
    store = _store()
    await _save(store, "r1", 0, "interrupted")
    await _save(store, "r1", 1, "interrupted")
    assert await sync_to_async(_rows)() == [(1, "interrupted")]
    assert await _reads(store) == (None, 1)


async def test_a_saved_snapshot_leaves_another_run_and_another_owner_alone() -> None:
    mine, other = _store(), _store("8")
    await _save(mine, "r2", 0)
    await _save(other, "r1", 0)
    await _save(other, "r1", 1, "interrupted")
    await _save(mine, "r1", 0)
    await _save(mine, "r1", 1)
    assert await sync_to_async(_rows)("r2") == [(0, "complete")]
    assert await sync_to_async(_rows)("r1", "8") == [(0, "complete"), (1, "interrupted")]
    assert await sync_to_async(_rows)() == [(1, "complete")]


async def test_a_fork_reads_the_earlier_run_s_snapshot_and_leaves_it_in_place() -> None:
    store = _store()
    for step in range(3):
        await _save(store, "parent", step)
    resumed = await store.latest_snapshot(run_id="parent")
    assert resumed is not None and resumed.step_index == 2
    await store.save_snapshot(
        ContinuableSnapshot(
            run_id="fork", step_index=3, messages=resumed.messages, parent_run_id="parent"
        )
    )
    await _save(store, "fork", 4)
    assert await sync_to_async(_rows)("parent") == [(2, "complete")]
    assert await sync_to_async(_rows)("fork") == [(4, "complete")]
    assert await _reads(store, "parent") == (2, 2)


# -- Tool effects -------------------------------------------------------------


async def test_record_tool_effect_upserts_on_run_and_call() -> None:
    store = _store()
    await store.record_tool_effect(
        ToolEffectRecord(tool_call_id="c1", tool_name="ship", run_id="r1", status="started")
    )
    await store.record_tool_effect(
        ToolEffectRecord(
            tool_call_id="c1",
            tool_name="ship",
            run_id="r1",
            status="completed",
            ended_at=_T0,
            idempotency_key="idem-1",
            effect_summary="shipped order 42",
        )
    )
    got = await store.get_tool_effect(run_id="r1", tool_call_id="c1")
    assert got is not None
    assert got.status == "completed"
    assert got.idempotency_key == "idem-1"
    assert got.effect_summary == "shipped order 42"
    assert await StoredToolEffect.objects.filter(owner_id="7", run_id="r1").acount() == 1


async def test_get_tool_effect_missing_returns_none() -> None:
    assert await _store().get_tool_effect(run_id="r1", tool_call_id="absent") is None


async def test_list_unresolved_returns_only_started_effects() -> None:
    store = _store()
    await store.record_tool_effect(
        ToolEffectRecord(tool_call_id="c1", tool_name="a", run_id="r1", status="started")
    )
    await store.record_tool_effect(
        ToolEffectRecord(tool_call_id="c2", tool_name="b", run_id="r1", status="completed")
    )
    unresolved = await store.list_unresolved_tool_effects(run_id="r1")
    assert [e.tool_call_id for e in unresolved] == ["c1"]


# -- Owner scoping (the security boundary) ------------------------------------


async def test_runs_snapshots_and_effects_are_owner_scoped() -> None:
    a, b = _store("7"), _store("99")
    await a.register_run(RunRecord(run_id="r1", agent_name="mine", started_at=_T0))
    await a.save_snapshot(ContinuableSnapshot(run_id="r1", step_index=0, messages=_messages()))
    await a.record_tool_effect(
        ToolEffectRecord(tool_call_id="c1", tool_name="x", run_id="r1", status="started")
    )

    # A different owner cannot read A's run by guessing the run_id.
    assert await b.get_run(run_id="r1") is None
    assert await b.latest_snapshot(run_id="r1") is None
    assert await b.get_tool_effect(run_id="r1", tool_call_id="c1") is None
    assert await b.list_runs() == []
    assert await b.list_events(run_id="r1") == []
    assert await b.list_unresolved_tool_effects(run_id="r1") == []

    assert (await a.get_run(run_id="r1")) is not None


# -- Anonymous handling -------------------------------------------------------


async def test_anonymous_disallowed_no_ops_every_method() -> None:
    store = DefaultStepStore(anonymous_request())
    await store.register_run(RunRecord(run_id="r1", started_at=_T0))
    await store.append_event(StepEvent(run_id="r1", kind="run_started", step_index=0))
    await store.save_snapshot(ContinuableSnapshot(run_id="r1", step_index=0, messages=[]))
    await store.record_tool_effect(
        ToolEffectRecord(tool_call_id="c1", tool_name="x", run_id="r1", status="started")
    )

    assert await store.get_run(run_id="r1") is None
    assert await store.list_runs() == []
    assert await store.list_newest_runs(limit=5) == []
    assert await store.list_events(run_id="r1") == []
    assert await store.latest_snapshot(run_id="r1") is None
    assert await store.get_tool_effect(run_id="r1", tool_call_id="c1") is None
    assert await store.list_unresolved_tool_effects(run_id="r1") == []
    # Nothing was written for the anonymous request.
    assert await StoredRun.objects.acount() == 0
    assert await StoredSnapshot.objects.acount() == 0
    assert await StoredToolEffect.objects.acount() == 0


@override_settings(SESSION_ENGINE="django.contrib.sessions.backends.cache")
async def test_anonymous_allowed_persists_under_a_session_bucket() -> None:
    request = anonymous_request()
    request.session = SessionStore()  # type: ignore[attr-defined]
    store = DefaultStepStore(request, allow_anonymous=True)
    await store.register_run(RunRecord(run_id="r1", agent_name="anon-run", started_at=_T0))

    got = await store.get_run(run_id="r1")
    assert got is not None and got.agent_name == "anon-run"
    row = await StoredRun.objects.aget(run_id="r1")
    assert row.owner_id.startswith("anon:")


# -- Approval claims ------------------------------------------------------------

_LEASE = timedelta(minutes=10)


def _asked(claimed_by: str, run_id: str = "asked", call: str = "c1") -> dict[str, str]:
    return {"run_id": run_id, "tool_call_id": call, "claimed_by": claimed_by}


async def _claim(store: DefaultStepStore, claimed_by: str, **approval: str) -> bool:
    return await store.claim_approval(**_asked(claimed_by, **approval), lease=_LEASE)


async def _settled(store: DefaultStepStore, claimed_by: str) -> None:
    assert await _claim(store, claimed_by) is True
    assert await store.settle_approval(**_asked(claimed_by)) is True


def _race(*claimed_by: str) -> list[bool]:
    """What each run is answered when all claim one approval on connections of their own."""
    start = threading.Barrier(len(claimed_by))
    answers: list[bool] = []

    def claim(run_id: str) -> None:
        start.wait(timeout=30)
        answers.append(async_to_sync(_claim)(_store(), run_id))
        connection.close()

    racers = [threading.Thread(target=claim, args=(run_id,)) for run_id in claimed_by]
    for racer in racers:
        racer.start()
    for racer in racers:
        racer.join()
    return sorted(answers)


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> list[datetime]:
    now = [_T0]
    monkeypatch.setattr(timezone, "now", lambda: now[0])
    return now


def test_the_default_store_hands_out_approvals() -> None:
    assert isinstance(_store(), ApprovalClaiming)


async def test_an_approval_is_claimed_by_one_run() -> None:
    store = _store()

    assert await _claim(store, "r1") is True
    assert await _claim(store, "r2") is False
    assert await _claim(store, "r1") is True


@pytest.mark.skipif(connection.vendor != "postgresql", reason="SQLite serialises its writers")
@pytest.mark.parametrize("left", ["free", "lapsed", "reopened"])
def test_of_runs_claiming_at_the_same_moment_one_wins(left: str) -> None:
    for _ in range(20):
        StoredApprovalClaim.objects.all().delete()
        if left == "lapsed":
            assert async_to_sync(_claim)(_store(), "dead") is True
            StoredApprovalClaim.objects.update(lease_expires_at=_T0)
        if left == "reopened":
            async_to_sync(_settled)(_store(), "stopped")
            assert async_to_sync(_store().reopen_approval)(**_asked("stopped")) is True

        assert _race("r1", "r2", "r3") == [False, False, True]


def test_taking_over_a_claim_is_a_conditional_update() -> None:
    async_to_sync(_claim)(_store(), "r1")

    with CaptureQueriesContext(connection) as queries:
        assert async_to_sync(_claim)(_store(), "r2") is False

    updates = [q["sql"] for q in queries.captured_queries if q["sql"].startswith("UPDATE")]
    assert len(updates) == 2 and all('"settled_at" IS NULL' in update for update in updates)
    assert '"claimed_by" = ' in updates[0].partition(" WHERE ")[2]
    assert '"lease_expires_at" < ' in updates[1].partition(" WHERE ")[2]


async def test_a_claim_given_back_can_be_taken_again() -> None:
    store = _store()
    await _claim(store, "r1")

    assert await store.release_approval(**_asked("r2")) is False
    assert await _claim(store, "r2") is False
    assert await store.release_approval(**_asked("r1")) is True
    assert await store.release_approval(**_asked("r1")) is False
    assert await _claim(store, "r2") is True


async def test_a_claim_past_its_lease_is_taken_over(clock: list[datetime]) -> None:
    store = _store()
    await _claim(store, "dead")
    clock[0] = _T0 + _LEASE
    assert await _claim(store, "r2") is False

    clock[0] += timedelta(microseconds=1)

    assert await _claim(store, "r2") is True
    assert await _claim(store, "r3") is False
    assert await store.release_approval(**_asked("dead")) is False
    assert await store.settle_approval(**_asked("dead")) is False


async def test_a_renewed_claim_lasts_a_lease_from_then(clock: list[datetime]) -> None:
    store = _store()
    await _claim(store, "r1")
    clock[0] = _T0 + _LEASE
    await _claim(store, "r1")

    clock[0] = _T0 + 2 * _LEASE

    assert await _claim(store, "r2") is False


async def test_a_settled_approval_never_lapses_and_is_not_given_back(
    clock: list[datetime],
) -> None:
    store = _store()
    await _claim(store, "r1")
    assert await store.settle_approval(**_asked("r2")) is False
    assert await store.settle_approval(**_asked("r1")) is True
    assert await store.settle_approval(**_asked("r1")) is True

    clock[0] = _T0 + 100 * _LEASE

    assert await store.release_approval(**_asked("r1")) is False
    assert [await _claim(store, run_id) for run_id in ("r1", "r2")] == [False, False]


async def test_a_settled_approval_is_reopened_by_its_run_and_claimed_by_one_other() -> None:
    store = _store()
    await _settled(store, "r1")

    assert await store.reopen_approval(**_asked("r1")) is True

    assert [await _claim(store, run_id) for run_id in ("r2", "r3")] == [True, False]
    assert await store.settle_approval(**_asked("r2")) is True


async def test_an_approval_is_not_reopened_by_a_run_that_does_not_hold_it() -> None:
    store = _store()
    assert await store.reopen_approval(**_asked("r1")) is False
    await _settled(store, "r1")

    assert await store.reopen_approval(**_asked("r2")) is False

    assert await _claim(store, "r2") is False
    assert await store.reopen_approval(**_asked("r1")) is True
    assert await store.reopen_approval(**_asked("r1")) is False


async def test_reopening_frees_only_the_approval_it_names() -> None:
    store = _store()
    others = ({"call": "c2"}, {"run_id": "asked-again"})
    for ids in ({}, *others):
        assert await _claim(store, "r1", **ids) is True

    assert await store.reopen_approval(**_asked("r1")) is True

    assert [await _claim(store, "r2", **ids) for ids in others] == [False, False]


@pytest.mark.parametrize("taken", [False, True], ids=["free", "taken"])
async def test_a_settle_that_lands_after_the_reopen_changes_nothing(taken: bool) -> None:
    store = _store()
    await _claim(store, "r1")
    assert await store.reopen_approval(**_asked("r1")) is True
    if taken:
        assert await _claim(store, "r2") is True
    before = [row async for row in StoredApprovalClaim.objects.values()]

    assert await store.settle_approval(**_asked("r1")) is False

    assert [row async for row in StoredApprovalClaim.objects.values()] == before
    assert await _claim(store, "r2") is True


@pytest.mark.skipif(connection.vendor != "postgresql", reason="SQLite serialises its writers")
@pytest.mark.parametrize("first", ["settle_approval", "reopen_approval"])
def test_a_settle_and_a_reopen_under_way_together_leave_the_approval_free(first: str) -> None:
    (second,) = {"settle_approval", "reopen_approval"} - {first}
    async_to_sync(_claim)(_store(), "r1")
    written, waited = threading.Event(), []

    def write_and_hold() -> None:
        with contextlib.closing(connection), transaction.atomic(), connection.cursor() as cursor:
            async_to_sync(getattr(_store(), first))(**_asked("r1"))
            written.set()
            give_up = time.monotonic() + 10
            while not waited and time.monotonic() < give_up:
                cursor.execute("SELECT 1 FROM pg_locks WHERE NOT granted")
                waited.extend(cursor.fetchall())

    holder = threading.Thread(target=write_and_hold)
    holder.start()
    assert written.wait(timeout=30)
    answer = async_to_sync(getattr(_store(), second))(**_asked("r1"))
    holder.join()

    assert waited, "the second write did not wait for the first"
    assert answer is (second == "reopen_approval")
    assert async_to_sync(_claim)(_store(), "r2") is True


async def test_a_run_past_its_lease_that_no_one_replaced_settles(clock: list[datetime]) -> None:
    store = _store()
    await _claim(store, "r1")
    clock[0] = _T0 + 2 * _LEASE

    assert await store.settle_approval(**_asked("r1")) is True
    assert await _claim(store, "r2") is False


async def test_settling_or_releasing_what_no_run_claimed_does_nothing() -> None:
    store = _store()

    assert await store.settle_approval(**_asked("r1")) is False
    assert await store.release_approval(**_asked("r1")) is False
    assert await _claim(store, "r1") is True


async def test_a_call_that_asks_again_is_claimed_apart_from_the_first() -> None:
    store = _store()
    for run_id in ("asked", "asked-again"):
        # A call that asks from inside its tool leaves an effect in the run that asked.
        await store.record_tool_effect(
            ToolEffectRecord(tool_call_id="c1", tool_name="x", run_id=run_id, status="started")
        )
    assert await _claim(store, "asked-again") is True
    assert await store.settle_approval(**_asked("asked-again")) is True

    assert await _claim(store, "r3", run_id="asked-again") is True
    assert await store.release_approval(**_asked("r3")) is False
    assert await _claim(store, "r4", run_id="asked-again") is False
    assert await _claim(store, "r4", call="c2") is True


async def test_a_claim_is_not_read_as_a_tool_effect() -> None:
    store = _store()
    await _claim(store, "r1")
    assert await store.get_tool_effect(run_id="asked", tool_call_id="c1") is None
    assert await store.list_unresolved_tool_effects(run_id="asked") == []

    effect = ToolEffectRecord(
        tool_call_id="c1", tool_name="x", run_id="asked", status="started", started_at=_T0
    )
    await store.record_tool_effect(effect)

    assert await store.get_tool_effect(run_id="asked", tool_call_id="c1") == effect
    assert await store.list_unresolved_tool_effects(run_id="asked") == [effect]
    assert await _claim(store, "r2") is False


async def test_deleting_tool_effects_frees_no_approval() -> None:
    store = _store()
    await _claim(store, "r1")
    await _claim(store, "r1", call="c2")
    assert await store.settle_approval(**_asked("r1", call="c2")) is True

    await StoredToolEffect.objects.all().adelete()

    assert [await _claim(store, "r2", call=call) for call in ("c1", "c2")] == [False, False]
    assert await store.settle_approval(**_asked("r1")) is True


async def test_a_claim_is_owner_scoped() -> None:
    assert await _claim(_store("7"), "r1") is True
    assert await _claim(_store("8"), "r2") is True
    assert await _store("8").release_approval(**_asked("r1")) is False
    assert await _store("8").settle_approval(**_asked("r1")) is False
    assert await _store("8").reopen_approval(**_asked("r1")) is False
    assert await _store("7").settle_approval(**_asked("r1")) is True
    assert await _store("8").reopen_approval(**_asked("r1")) is False


async def test_an_anonymous_approval_the_store_records_nothing_for_still_runs() -> None:
    store = DefaultStepStore(anonymous_request())

    assert [await _claim(store, run_id) for run_id in ("r1", "r2")] == [True, True]
    assert await store.settle_approval(**_asked("r1")) is True
    assert await store.release_approval(**_asked("r2")) is True
    assert await store.reopen_approval(**_asked("r1")) is True
    assert await StoredApprovalClaim.objects.acount() == 0


@override_settings(SESSION_ENGINE="django.contrib.sessions.backends.cache")
async def test_an_anonymous_approval_kept_under_a_session_is_claimed_once() -> None:
    request = anonymous_request()
    request.session = SessionStore()  # type: ignore[attr-defined]
    store = DefaultStepStore(request, allow_anonymous=True)

    assert [await _claim(store, run_id) for run_id in ("r1", "r2")] == [True, False]


async def test_a_claim_takes_ids_as_wide_as_their_columns_and_refuses_longer_ones() -> None:
    run, call = at_limit(StoredApprovalClaim, "run_id"), at_limit(StoredToolEffect, "tool_call_id")
    assert await _claim(_store(), run, run_id=run, call=call) is True

    for ids in (
        {"run_id": too_long(StoredApprovalClaim, "run_id")},
        {"call": too_long(StoredToolEffect, "tool_call_id")},
    ):
        with pytest.raises(IdentifierTooLongError):
            await _claim(_store(), "r1", **ids)
    with pytest.raises(IdentifierTooLongError):
        await _claim(_store(too_long(StoredApprovalClaim, "owner_id")), "r1")
    assert await StoredApprovalClaim.objects.acount() == 1


# -- Writes sent twice ---------------------------------------------------------

_LATER = _T0 + timedelta(minutes=1)
_needs_two_writers = pytest.mark.skipif(
    connection.vendor == "sqlite", reason="SQLite serialises its writers"
)


def _event(key: str | None = "0:1:run_started:", **fields: Any) -> StepEvent:
    kept = {"run_id": "r1", "kind": "run_started", "step_index": 1, "timestamp": _T0, **fields}
    return StepEvent(idempotency_key=key, **kept)


def _snapshot(key: str | None = "0:1:complete", **fields: Any) -> ContinuableSnapshot:
    kept = {"run_id": "r1", "step_index": 1, "timestamp": _T0, "messages": _messages(), **fields}
    return ContinuableSnapshot(idempotency_key=key, **kept)


def _run(registration_id: str | None = "first", **fields: Any) -> RunRecord:
    kept = {"run_id": "r1", "agent_name": "one", "started_at": _T0, **fields}
    return RunRecord(registration_id=registration_id, **kept)


async def test_an_event_sent_twice_is_stored_once() -> None:
    store = _store()
    await store.append_event(_event())
    await store.append_event(_event(timestamp=_LATER))

    assert await store.list_events(run_id="r1") == [_event()]


async def test_an_event_key_counts_as_written_for_one_run_of_one_owner() -> None:
    for pk, run_id, key in (("7", "r1", "a"), ("7", "r1", "A"), ("7", "r2", "a"), ("8", "r1", "a")):
        await _store(pk).append_event(_event(key, run_id=run_id))

    assert [event.idempotency_key for event in await _store().list_events(run_id="r1")] == [
        "a",
        "A",
    ]
    assert len(await _store().list_events(run_id="r2")) == 1
    assert len(await _store("8").list_events(run_id="r1")) == 1


async def test_an_event_key_may_be_longer_than_an_id() -> None:
    store, call = _store(), at_limit(StoredStepEvent, "tool_call_id")
    events = [_event(f"{n}:1:tool_call_started:{call}", tool_call_id=call) for n in (0, 1, 0)]
    for event in events:
        await store.append_event(event)

    assert await store.list_events(run_id="r1") == events[:2]


async def test_events_with_no_key_are_all_stored() -> None:
    store = _store()
    await store.append_event(_event(None))
    await store.append_event(_event(None))

    assert await store.list_events(run_id="r1") == [_event(None), _event(None)]


async def test_an_event_the_database_refuses_for_another_reason_is_not_taken_for_a_repeat() -> None:
    await _store().append_event(_event("another"))
    await _store().append_event(_event(run_id="r2"))
    await _store("8").append_event(_event())

    with pytest.raises(IntegrityError):
        await _store().append_event(_event(kind=None))


async def test_a_snapshot_sent_twice_is_stored_once() -> None:
    store = _store()
    await store.save_snapshot(_snapshot())
    await store.save_snapshot(_snapshot(timestamp=_LATER))

    stored = await store.latest_snapshot(run_id="r1")
    assert stored is not None
    assert (stored.timestamp, stored.idempotency_key) == (_T0, "0:1:complete")
    assert await StoredSnapshot.objects.acount() == 1


@pytest.mark.parametrize("state", ["complete", "interrupted"])
async def test_a_snapshot_sent_again_after_a_newer_one_does_not_come_back(
    state: SnapshotState,
) -> None:
    store = _store()
    older = _snapshot(f"0:1:{state}", state=state)
    await store.save_snapshot(older)
    await store.save_snapshot(_snapshot("1:2:complete", step_index=2))
    await store.save_snapshot(older)

    assert await sync_to_async(_rows)() == [(2, "complete")]
    assert await _reads(store) == (2, 2)


async def test_a_snapshot_key_counts_as_written_for_one_run_of_one_owner() -> None:
    await _store().save_snapshot(_snapshot("a"))
    await _store().save_snapshot(_snapshot("A", step_index=2))
    await _store().save_snapshot(_snapshot("a", run_id="r2", step_index=3))
    await _store("8").save_snapshot(_snapshot("a", step_index=4))

    assert await _reads(_store()) == (2, 2)
    assert await _reads(_store(), "r2") == (3, 3)
    assert await _reads(_store("8")) == (4, 4)


async def test_a_snapshot_with_no_key_supersedes_one_with_a_key() -> None:
    store = _store()
    await store.save_snapshot(_snapshot())
    await store.save_snapshot(_snapshot(None, step_index=2))
    await store.save_snapshot(_snapshot(None, step_index=3))

    assert await _reads(store) == (3, 3)


def test_a_snapshot_that_could_not_be_saved_can_be_sent_again() -> None:
    _save_now(0)

    def refuse(**kwargs: Any) -> None:
        raise RuntimeError("no delete")

    pre_delete.connect(refuse, sender=StoredSnapshot)
    try:
        with pytest.raises(RuntimeError, match="no delete"):
            _store()._save_snapshot(_snapshot())
    finally:
        pre_delete.disconnect(refuse, sender=StoredSnapshot)
    _store()._save_snapshot(_snapshot())

    assert _rows() == [(1, "complete")]


async def test_a_run_registered_twice_keeps_its_first_registration() -> None:
    store = _store()
    await store.register_run(_run())
    await store.register_run(_run(agent_name="two", started_at=_LATER))

    assert await store.get_run(run_id="r1") == _run()


@pytest.mark.parametrize("held", ["first", None])
async def test_a_run_is_not_registered_again_by_another_registration(held: str | None) -> None:
    store = _store()
    await store.register_run(_run(held))

    with pytest.raises(ValueError, match="run_id 'r1' is already in the store"):
        await store.register_run(_run("second", agent_name="two"))

    assert await store.get_run(run_id="r1") == _run(held)


async def test_a_registration_with_no_id_overwrites_the_run_and_leaves_its_id() -> None:
    store = _store()
    await store.register_run(_run())
    await store.register_run(_run(None, agent_name="two"))

    assert await store.get_run(run_id="r1") == _run(agent_name="two")


async def test_the_harness_can_retry_a_registration_and_not_take_the_run() -> None:
    harness = StepPersistence(store=_store(), run_id="r1")
    asked = {"run_id": "r1", "conversation_id": "t1", "parent_run_id": None, "agent_name": None}
    await harness._register_run(**asked, metadata={}, registration_id="first")
    await harness._register_run(**asked, metadata={}, registration_id="first")

    with pytest.raises(ValueError, match="'r1' is already in the store"):
        await harness._register_run(**asked, metadata={}, registration_id="second")


def test_a_write_sent_twice_leaves_the_callers_transaction_usable() -> None:
    store = _store()
    with transaction.atomic():
        for _ in range(2):
            store._append_event(_event())
            store._save_snapshot(_snapshot())
            store._register_run(_run())
        store._append_event(_event("1:2:run_completed:", kind="run_completed"))

    assert [event.kind for event in store._list_events("r1")] == ["run_started", "run_completed"]
    assert _rows() == [(1, "complete")]


def _at_once(*writes: Callable[[], None]) -> list[Exception]:
    """What the writes raise when each is sent at one moment on a connection of its own."""
    start, raised = threading.Barrier(len(writes)), []

    def send(write: Callable[[], None]) -> None:
        with contextlib.closing(connection):
            start.wait(timeout=30)
            try:
                write()
            except Exception as error:
                raised.append(error)

    senders = [threading.Thread(target=send, args=(write,)) for write in writes]
    for sender in senders:
        sender.start()
    for sender in senders:
        sender.join()
    return raised


@_needs_two_writers
def test_of_two_retries_at_the_same_moment_one_is_stored() -> None:
    for number in range(20):
        run_id = f"r{number}"
        for method, record in (
            ("_append_event", _event(run_id=run_id)),
            ("_save_snapshot", _snapshot(run_id=run_id)),
            ("_register_run", _run(run_id=run_id)),
        ):
            write = partial(getattr(_store(), method), record)
            assert _at_once(write, write) == []

        assert len(_store()._list_events(run_id)) == 1
        assert _rows(run_id) == [(1, "complete")]


@_needs_two_writers
def test_of_two_registrations_at_the_same_moment_one_takes_the_run() -> None:
    for number in range(20):
        runs = [_run(name, run_id=f"r{number}") for name in ("first", "second")]
        [refused] = _at_once(*(partial(_store()._register_run, run) for run in runs))

        assert isinstance(refused, ValueError)


@_needs_two_writers
@pytest.mark.parametrize(
    ("method", "record"), [("_append_event", _event()), ("_save_snapshot", _snapshot())]
)
@pytest.mark.parametrize("commits", [True, False])
def test_a_retry_waits_for_the_write_under_way(method: str, record: Any, commits: bool) -> None:
    """It is a repeat of a write that commits, and the only copy of one that does not."""
    written, retried = threading.Event(), threading.Event()

    def write_and_hold() -> None:
        with contextlib.closing(connection), transaction.atomic():
            getattr(_store(), method)(record)
            written.set()
            assert not retried.wait(timeout=0.5), "the retry did not wait"
            transaction.set_rollback(not commits)

    holder = threading.Thread(target=write_and_hold)
    holder.start()
    assert written.wait(timeout=30)
    with transaction.atomic():
        getattr(_store(), method)(replace(record, timestamp=_LATER))
        retried.set()
    holder.join()

    stored = StoredStepEvent if method == "_append_event" else StoredSnapshot
    assert [row.timestamp for row in stored.objects.all()] == [_T0 if commits else _LATER]


# -- Identifier widths ---------------------------------------------------------


def _write(model: type[Model], **ids: str) -> tuple[str, object]:
    """The store method that writes ``model`` and the record it writes, carrying ``ids``."""
    fields = {"run_id": "r1", **ids}
    if model is StoredRun:
        return "register_run", RunRecord(started_at=_T0, **fields)
    if model is StoredStepEvent:
        return "append_event", StepEvent(kind="run_started", step_index=0, **fields)
    if model is StoredSnapshot:
        return "save_snapshot", ContinuableSnapshot(step_index=0, messages=[], **fields)
    effect = {"tool_call_id": "call-1", **fields}
    return "record_tool_effect", ToolEffectRecord(tool_name="search", status="started", **effect)


_GUARDED = [
    (StoredRun, "run_id"),
    (StoredRun, "conversation_id"),
    (StoredRun, "parent_run_id"),
    (StoredStepEvent, "run_id"),
    (StoredStepEvent, "conversation_id"),
    (StoredStepEvent, "parent_run_id"),
    (StoredStepEvent, "tool_call_id"),
    (StoredSnapshot, "run_id"),
    (StoredSnapshot, "conversation_id"),
    (StoredSnapshot, "parent_run_id"),
    (StoredToolEffect, "run_id"),
    (StoredToolEffect, "tool_call_id"),
]


@pytest.mark.parametrize(("model", "field"), _GUARDED)
async def test_a_write_refuses_an_id_longer_than_its_column(model: type[Model], field: str) -> None:
    method, record = _write(model, **{field: too_long(model, field)})

    with pytest.raises(IdentifierTooLongError, match=refusal(model, field)):
        await getattr(_store(), method)(record)

    assert await model.objects.acount() == 0


@pytest.mark.parametrize("model", [StoredRun, StoredStepEvent, StoredSnapshot, StoredToolEffect])
async def test_a_write_refuses_an_owner_longer_than_its_column(model: type[Model]) -> None:
    method, record = _write(model)

    with pytest.raises(IdentifierTooLongError, match=refusal(model, "owner_id")):
        await getattr(_store(too_long(model, "owner_id")), method)(record)

    assert await model.objects.acount() == 0


@pytest.mark.parametrize("model", [StoredRun, StoredStepEvent, StoredSnapshot, StoredToolEffect])
async def test_a_write_takes_ids_exactly_as_wide_as_their_columns(model: type[Model]) -> None:
    fields = [field for guarded, field in _GUARDED if guarded is model]
    method, record = _write(model, **{field: at_limit(model, field) for field in fields})

    await getattr(_store(at_limit(model, "owner_id")), method)(record)

    assert await model.objects.acount() == 1


async def test_reads_with_an_over_long_id_find_nothing() -> None:
    store = _store()
    await store.register_run(RunRecord(run_id="r1", started_at=_T0))
    run = too_long(StoredRun, "run_id")
    call = too_long(StoredToolEffect, "tool_call_id")

    assert await store.get_run(run_id=run) is None
    assert await store.list_runs(parent_run_id=run, conversation_id=run) == []
    assert await store.list_events(run_id=run) == []
    assert await store.latest_snapshot(run_id=run) is None
    assert await store.get_tool_effect(run_id=run, tool_call_id=call) is None
    assert await store.list_unresolved_tool_effects(run_id=run) == []
    assert await _store(too_long(StoredRun, "owner_id")).get_run(run_id="r1") is None


@pytest.mark.parametrize("field", ["run_id", "conversation_id", "parent_run_id", "tool_call_id"])
def test_check_identifiers_refuses_an_id_past_its_column_without_a_query(
    field: str, django_assert_num_queries: Any
) -> None:
    store = DefaultStepStore(authed_request("7"))
    with (
        django_assert_num_queries(0),
        pytest.raises(IdentifierTooLongError, match=refusal(StoredStepEvent, field)),
    ):
        store.check_identifiers(**{field: too_long(StoredStepEvent, field)})


def test_check_identifiers_accepts_ids_at_their_column_width_and_skips_none() -> None:
    DefaultStepStore(authed_request("7")).check_identifiers(
        run_id=at_limit(StoredRun, "run_id"),
        tool_call_id=at_limit(StoredToolEffect, "tool_call_id"),
    )


def test_check_identifiers_needs_no_owner() -> None:
    DefaultStepStore(anonymous_request()).check_identifiers(run_id="r1")
    with pytest.raises(IdentifierTooLongError):
        DefaultStepStore(anonymous_request()).check_identifiers(
            run_id=too_long(StoredRun, "run_id")
        )


@pytest.mark.parametrize(
    ("model", "field"),
    [
        (StoredRun, "run_id"),
        (StoredStepEvent, "conversation_id"),
        (StoredSnapshot, "parent_run_id"),
        (StoredToolEffect, "tool_call_id"),
    ],
)
def test_check_identifiers_reads_each_model_that_keeps_the_id(
    model: type[Model], field: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(model._meta.get_field(field), "max_length", 10)
    with pytest.raises(IdentifierTooLongError, match="over its 10-character limit"):
        DefaultStepStore(authed_request("7")).check_identifiers(**{field: "x" * 11})


def test_check_identifiers_reads_the_model_that_keeps_the_snapshot_keys(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    keys = apps.get_model("django_spec_agents_store", "StoredSnapshotKey")
    monkeypatch.setattr(keys._meta.get_field("run_id"), "max_length", 10)
    with pytest.raises(IdentifierTooLongError, match="over its 10-character limit"):
        DefaultStepStore(authed_request("7")).check_identifiers(run_id="x" * 11)
