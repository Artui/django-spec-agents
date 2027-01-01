from __future__ import annotations

import json
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import timedelta
from decimal import Decimal
from io import StringIO
from typing import Any

import pytest
from asgiref.sync import async_to_sync
from django.apps import apps
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection, transaction
from django.db.models import Model
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from pydantic_ai_harness.spend_limits import SpendEntry
from pydantic_ai_harness.step_persistence import ContinuableSnapshot, RunRecord, continue_run

from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.contrib.store.default_spend_store import DefaultSpendStore
from django_spec_agents.contrib.store.default_step_store import DefaultStepStore
from django_spec_agents.contrib.store.management.commands import agent_store_prune_runs
from django_spec_agents.contrib.store.models import (
    StoredApprovalClaim,
    StoredConversation,
    StoredInboundMessage,
    StoredMemoryOperation,
    StoredRun,
    StoredRunLog,
    StoredSnapshot,
    StoredSnapshotKey,
    StoredStepEvent,
    StoredThreadRun,
    StoredToolEffect,
)
from django_spec_agents.persistence.run_not_parked_error import RunNotParkedError
from django_spec_agents.persistence.types.conversation import Conversation
from django_spec_agents.persistence.types.run_claim import RunClaim
from django_spec_agents.persistence.types.run_outcome import RunOutcome
from django_spec_agents.persistence.types.run_waiting import RunWaiting
from tests.contrib.store.reads_elsewhere import ReadsElsewhere
from tests.request_helpers import authed_request

pytestmark = pytest.mark.django_db(transaction=True)

COMMAND = "agent_store_prune_runs"
_AGE = "30d"
_OLD = timedelta(days=100)
_NEW = timedelta(days=1)
_STEPS = {"StoredRun", "StoredSnapshot", "StoredSnapshotKey", "StoredStepEvent", "StoredToolEffect"}
_ONE_RUN = "what 1 run(s) stored: 1 snapshot(s), 1 step event(s), 1 tool effect(s)."
_NOTHING = "what 0 run(s) stored: 0 snapshot(s), 0 step event(s), 0 tool effect(s)."


def _run(
    run_id: str, thread_id: str | None = "t1", *, age: timedelta = _OLD, pk: str = "7"
) -> None:
    """A run's row, snapshot, key, event and tool effect, all of one age."""
    then = timezone.now() - age
    run = {"owner_id": pk, "run_id": run_id}
    filed = {**run, "conversation_id": thread_id}
    StoredRun.objects.create(**filed, started_at=then)
    StoredSnapshot.objects.create(**filed, step_index=1, timestamp=then)
    StoredSnapshotKey.objects.create(**run, idempotency_digest="d")
    StoredStepEvent.objects.create(**filed, kind="run_started", step_index=0, timestamp=then)
    StoredToolEffect.objects.create(
        **run, tool_call_id="c1", tool_name="x", status="completed", started_at=then, ended_at=then
    )


def _thread(**fields: Any) -> None:
    fields = {"updated_at": timezone.now() - _OLD, "last_run_id": "r1", **fields}
    StoredThreadRun.objects.create(owner_id="7", thread_id="t1", **fields)


def _claim(*, lease: timedelta, settled: bool = False) -> None:
    now = timezone.now()
    StoredApprovalClaim.objects.create(
        owner_id="7",
        run_id="r1",
        tool_call_digest="d",
        claimed_by="r2",
        claimed_at=now - _OLD,
        lease_expires_at=now + lease,
        settled_at=now - _OLD if settled else None,
    )


def _prune(*args: str, age: str = _AGE) -> str:
    out = StringIO()
    call_command(COMMAND, "--older-than", age, *args, stdout=out)
    return out.getvalue()


def _holding(text: str) -> set[str]:
    """Every model of the app with a row that holds ``text``."""
    return {
        model.__name__
        for model in apps.get_app_config("django_spec_agents_store").get_models()
        if text in json.dumps(list(model.objects.values_list()), default=str)
    }


def _runs() -> set[tuple[str, str]]:
    return set(StoredRun.objects.values_list("owner_id", "run_id"))


@contextmanager
def _just_before(verb: str, act: Callable[[], None]) -> Iterator[list[str]]:
    """Run ``act`` before the first statement that starts with ``verb``."""
    ran: list[str] = []

    def hook(execute: Any, sql: str, params: Any, many: bool, context: Any) -> Any:
        if sql.startswith(verb) and not ran:
            ran.append(sql)
            act()
        return execute(sql, params, many, context)

    with connection.execute_wrapper(hook):
        yield ran


# -- A thread's runs go together ------------------------------------------------


def test_a_threads_runs_go_together_once_its_last_activity_is_old() -> None:
    _run("run-one")
    _run("run-two", age=timedelta(days=20))
    _run("run-else", "t2", age=_NEW)

    assert _NOTHING in _prune()
    assert _runs() == {("7", "run-one"), ("7", "run-two"), ("7", "run-else")}

    assert "Deleted what 2 run(s) stored: 2 snapshot(s), 2 step event(s), 2 tool" in _prune(
        age="10d"
    )
    assert _holding("run-one") == _holding("run-two") == set()
    assert _holding("run-else") == _STEPS


def _recent_effect(field: str) -> None:
    StoredToolEffect.objects.filter(run_id="r1").update(**{field: timezone.now()})


def _recent_step(model: type[Model], **fields: Any) -> None:
    model.objects.create(owner_id="7", run_id="r2", conversation_id="t1", **fields)


def _recent_log() -> None:
    now = timezone.now()
    StoredRunLog.objects.create(
        owner_id="7", run_id="r2", thread_id="t1", started_at=now - _OLD, updated_at=now
    )


@pytest.mark.parametrize(
    "act",
    [
        lambda: _recent_step(StoredRun, started_at=timezone.now()),
        lambda: _recent_step(StoredSnapshot, step_index=1, timestamp=timezone.now()),
        lambda: _recent_step(StoredStepEvent, step_index=1, timestamp=timezone.now()),
        lambda: _recent_effect("started_at"),
        lambda: _recent_effect("ended_at"),
        _recent_log,
        lambda: _thread(updated_at=timezone.now()),
        lambda: StoredInboundMessage.objects.create(owner_id="7", thread_id="t1", kind="user"),
        lambda: StoredConversation.objects.create(owner_id="7", thread_id="t1"),
        lambda: StoredConversation.objects.create(owner_id="7", scope="a", thread_id="t1"),
        lambda: StoredConversation.objects.create(owner_id="7", thread_id="a:t1"),
    ],
    ids=[
        "run",
        "snapshot",
        "event",
        "effect-started",
        "effect-ended",
        "log",
        "thread",
        "queued",
        "conversation",
        "conversation-in-a-scope",
        "conversation-behind-a-key",
    ],
)
def test_each_kind_of_recent_activity_keeps_the_threads_old_runs(act: Callable[[], None]) -> None:
    _run("r1")
    _run("control", "t2")
    act()

    assert _ONE_RUN in _prune()

    assert ("7", "r1") in _runs()
    assert _holding("control") == set()
    assert StoredSnapshotKey.objects.filter(run_id="r1").exists()


def test_an_old_conversation_stays_and_so_do_its_log_and_status() -> None:
    _run("r1")
    _thread(status="idle")
    then = timezone.now() - _OLD
    StoredConversation.objects.create(owner_id="7", thread_id="t1", title="asked")
    StoredConversation.objects.update(updated_at=then)
    StoredRunLog.objects.create(
        owner_id="7", run_id="r1", thread_id="t1", started_at=then, updated_at=then
    )

    assert _ONE_RUN in _prune()

    assert _holding("r1") == {"StoredRunLog", "StoredThreadRun"}
    assert _holding("asked") == {"StoredConversation"}


def test_a_run_of_no_thread_goes_by_its_own_age() -> None:
    _run("run-old", None)
    _run("run-new", None, age=_NEW)

    assert _ONE_RUN in _prune()

    assert _holding("run-old") == set()
    assert _holding("run-new") == _STEPS


def test_a_run_with_only_events_goes_too() -> None:
    then = timezone.now() - _OLD
    for run_id, thread_id in (("r1", "t1"), ("r2", None)):
        StoredStepEvent.objects.create(
            owner_id="7", run_id=run_id, conversation_id=thread_id, step_index=0, timestamp=then
        )

    assert "2 run(s) stored: 0 snapshot(s), 2 step event(s), 0 tool effect(s)." in _prune()

    assert not StoredStepEvent.objects.exists()


# -- What survives whatever its age ----------------------------------------------


@pytest.mark.parametrize(
    "fields",
    [
        {"status": "waiting"},
        {"status": "running", "active_run_id": "r2", "lease_expires_at": _NEW},
        {"status": "running", "prior_status": "waiting", "lease_expires_at": _NEW},
    ],
    ids=["waiting", "live", "live-over-a-wait"],
)
def test_a_waiting_or_live_thread_keeps_its_runs_whatever_their_age(fields: dict[str, Any]) -> None:
    _run("r1")
    _run("r2")
    _run("control", "t2")
    if "lease_expires_at" in fields:
        fields = {**fields, "lease_expires_at": timezone.now() + _NEW}
    _thread(**fields)

    assert _ONE_RUN in _prune("--dry-run")
    assert _ONE_RUN in _prune()

    assert _holding("r1") >= _STEPS
    assert _holding("r2") >= _STEPS
    assert _holding("control") == set()


def test_a_thread_whose_lease_lapsed_over_a_wait_is_pruned() -> None:
    _run("r1")
    lapsed = timezone.now() - _OLD
    _thread(status="running", prior_status="waiting", lease_expires_at=lapsed)

    assert _ONE_RUN in _prune()

    assert not StoredRun.objects.exists()


@pytest.mark.parametrize(
    ("claim", "kept"),
    [
        ({"lease": _NEW}, {("7", "r1"), ("7", "r2")}),
        ({"lease": -_NEW}, set()),
        ({"lease": _NEW, "settled": True}, set()),
    ],
    ids=["live", "lapsed", "settled"],
)
def test_no_claim_is_pruned_and_a_live_one_keeps_its_thread(
    claim: dict[str, Any], kept: set[tuple[str, str]]
) -> None:
    _run("r1")
    _run("r2")
    _run("control", "t2")
    _claim(**claim)
    before = StoredApprovalClaim.objects.values().get()

    _prune()

    assert StoredApprovalClaim.objects.values().get() == before
    assert _runs() == kept


def test_the_same_ids_of_two_owners_do_not_cross() -> None:
    _run("r1", pk="7")
    _run("r1", pk="8")
    _run("r3", "t3", pk="8")
    StoredThreadRun.objects.create(owner_id="8", thread_id="t1", status="waiting")
    now = timezone.now()
    StoredApprovalClaim.objects.create(
        owner_id="8", run_id="r1", tool_call_digest="d", claimed_at=now, lease_expires_at=now + _NEW
    )
    StoredConversation.objects.create(owner_id="7", thread_id="t3")

    assert "Deleted what 2 run(s) stored: 2 snapshot(s)" in _prune()

    assert _runs() == {("8", "r1")}
    for model in (StoredSnapshot, StoredSnapshotKey, StoredStepEvent, StoredToolEffect):
        assert model.objects.values_list("owner_id", "run_id").get() == ("8", "r1")


def test_the_effects_and_keys_of_a_run_another_thread_has_since_registered_stay() -> None:
    _run("r1")
    StoredRun.objects.update(conversation_id="t2", started_at=timezone.now())

    _prune()

    assert _holding("r1") == {"StoredRun", "StoredSnapshotKey", "StoredToolEffect"}


# -- Dry run, batches and races ---------------------------------------------------


def test_a_dry_run_deletes_nothing_and_prints_the_same_counts() -> None:
    _run("r1")
    _run("r2")
    _run("alone", None)
    _run("moved", "t3")
    StoredRun.objects.filter(run_id="moved").update(conversation_id="t4")
    _run("kept", "t5", age=_NEW)
    StoredMemoryOperation.objects.create(owner_id="7", operation_id="o1")
    StoredMemoryOperation.objects.update(created_at=timezone.now() - _OLD)
    models = list(apps.get_app_config("django_spec_agents_store").get_models())
    before = [list(model.objects.order_by("pk").values()) for model in models]

    would = _prune("--dry-run")

    assert [list(model.objects.order_by("pk").values()) for model in models] == before
    assert would == (
        "Would delete what 5 run(s) stored: "
        "4 snapshot(s), 4 step event(s), 4 tool effect(s).\n"
        "Would delete 1 memory receipt(s).\n"
    )
    assert _prune() == would.replace("Would delete", "Deleted")
    assert _runs() == {("7", "kept")}


def test_rows_are_deleted_in_batches() -> None:
    then = timezone.now() - _OLD
    names = [f"r{number:03}" for number in range(501)]
    for model, fields in (
        (StoredRun, {"conversation_id": "t1", "started_at": then}),
        (StoredSnapshot, {"conversation_id": "t1", "step_index": 0, "timestamp": then}),
        (StoredStepEvent, {"conversation_id": "t1", "step_index": 0, "timestamp": then}),
        (StoredToolEffect, {"tool_call_id": "c1", "started_at": then}),
        (StoredSnapshotKey, {"idempotency_digest": "d"}),
    ):
        rows = [model(owner_id="7", run_id=name, **fields) for name in names]
        model.objects.bulk_create(rows)
    receipts = [StoredMemoryOperation(owner_id="7", operation_id=name) for name in names]
    StoredMemoryOperation.objects.bulk_create(receipts)
    StoredMemoryOperation.objects.update(created_at=then)

    StoredToolEffect.objects.filter(run_id=names[-1]).update(ended_at=timezone.now())
    assert "what 0 run(s) stored" in _prune("--dry-run")
    StoredToolEffect.objects.update(ended_at=then)

    with CaptureQueriesContext(connection) as ran:
        output = _prune()

    assert "501 run(s) stored: 501 snapshot(s), 501 step event(s), 501 tool effect(s)." in output
    assert "Deleted 501 memory receipt(s)." in output
    for model in (
        StoredRun,
        StoredSnapshot,
        StoredStepEvent,
        StoredToolEffect,
        StoredSnapshotKey,
        StoredMemoryOperation,
    ):
        assert not model.objects.exists()
        delete = f'DELETE FROM "{model._meta.db_table}"'
        assert len([q for q in ran if q["sql"].startswith(delete)]) == 2


def _save_step(thread_id: str | None = "t1") -> None:
    """What a run without a run store writes: its snapshot, with the key in one transaction."""
    snapshot = ContinuableSnapshot(
        run_id="r1",
        step_index=2,
        messages=[],
        conversation_id=thread_id,
        timestamp=timezone.now(),
        idempotency_key="late",
    )
    DefaultStepStore(authed_request())._save_snapshot(snapshot)


@pytest.mark.parametrize("thread_id", ["t1", None], ids=["thread", "run-of-no-thread"])
def test_a_thread_used_after_it_was_chosen_keeps_everything(thread_id: str | None) -> None:
    """The first ``UPDATE`` is the lock, so what is checked after it sees the step."""
    _run("r1", thread_id)

    with _just_before("UPDATE", lambda: _save_step(thread_id)) as ran:
        assert _NOTHING in _prune()

    assert ran
    assert _holding("r1") == _STEPS


def test_a_step_written_during_the_delete_stays_with_its_key() -> None:
    _run("r1")

    with _just_before("DELETE", _save_step) as ran:
        _prune()

    assert ran
    assert StoredSnapshot.objects.get().step_index == 2
    assert StoredSnapshotKey.objects.filter(run_id="r1").exists()


@pytest.mark.parametrize(
    ("model", "fields"),
    [
        (StoredRun, {"started_at": _NEW}),
        (StoredStepEvent, {"timestamp": _NEW}),
        (StoredToolEffect, {"started_at": _NEW, "ended_at": None}),
        (StoredToolEffect, {"ended_at": _NEW}),
    ],
    ids=["run", "event", "effect-started", "effect-ended"],
)
def test_a_row_written_again_during_the_delete_stays(
    model: type[Model], fields: dict[str, Any]
) -> None:
    _run("r1")
    now = timezone.now()
    written = {name: age if age is None else now - age for name, age in fields.items()}

    with _just_before("DELETE", lambda: model.objects.update(**written)) as ran:
        _prune()

    assert ran
    assert _holding("r1") == {model.__name__}


@pytest.mark.skipif(connection.vendor != "postgresql", reason="SQLite serialises its writers")
def test_a_claim_not_yet_committed_makes_the_prune_wait_and_keep_the_thread() -> None:
    _run("r1")
    _thread(status="idle")
    claimed, go_on = threading.Event(), threading.Event()
    output: list[str] = []

    def claim() -> None:
        with transaction.atomic():
            async_to_sync(DefaultRunStore().claim)(
                "t1", "r2", request=authed_request(), lease=timedelta(minutes=5)
            )
            claimed.set()
            go_on.wait(timeout=10)
        connection.close()

    def prune() -> None:
        output.append(_prune())
        connection.close()

    claiming, pruning = threading.Thread(target=claim), threading.Thread(target=prune)
    claiming.start()
    assert claimed.wait(timeout=10)
    pruning.start()
    pruning.join(timeout=0.5)
    waited = pruning.is_alive()
    go_on.set()
    claiming.join()
    pruning.join()

    assert waited
    assert _NOTHING in output[0]
    assert _holding("r1") >= _STEPS


@pytest.mark.parametrize("args", [(), ("--dry-run",)])
def test_a_thread_is_judged_on_the_database_it_writes(args: tuple[str, ...]) -> None:
    _run("r1")
    _run("r2", "t2")
    StoredConversation.objects.create(owner_id="7", thread_id="t2")

    with override_settings(DATABASE_ROUTERS=[ReadsElsewhere()]):
        assert _ONE_RUN in _prune(*args)

    assert _runs() == ({("7", "r1"), ("7", "r2")} if args else {("7", "r2")})


# -- What else the page says -------------------------------------------------------


def test_a_memory_receipt_goes_by_its_own_age() -> None:
    for name in ("old", "new"):
        StoredMemoryOperation.objects.create(owner_id="7", operation_id=name)
    old = StoredMemoryOperation.objects.filter(operation_id="old")
    old.update(created_at=timezone.now() - _OLD)

    assert "Deleted 1 memory receipt(s)." in _prune()

    assert StoredMemoryOperation.objects.get().operation_id == "new"


async def _spent(key: str) -> int:
    return (await DefaultSpendStore().get_many([key]))[key].requests


def test_a_pruned_thread_and_a_strangers_deleted_one_keep_the_works_total() -> None:
    key = "work_item|total|t1|total"
    entry = SpendEntry(key=key, usd=Decimal(1), tokens=1, requests=1, unpriced=0, ttl=None)
    async_to_sync(DefaultSpendStore().add_many)([entry])
    _run("r1")

    assert _ONE_RUN in _prune()
    assert async_to_sync(_spent)(key) == 1

    conversations, stranger = DefaultConversationStore(), authed_request("8")
    async_to_sync(conversations.save)(Conversation(thread_id="t1", messages=[]), request=stranger)
    async_to_sync(conversations.delete)("t1", request=stranger)
    assert async_to_sync(_spent)(key) == 1


def test_a_pruned_run_cannot_be_resumed_and_a_fork_of_it_still_can() -> None:
    _run("r1")
    _run("r2", "t2", age=_NEW)
    StoredRun.objects.filter(run_id="r2").update(parent_run_id="r1")
    steps = DefaultStepStore(authed_request())
    assert async_to_sync(continue_run)(steps, run_id="r1") == []

    _prune()

    with pytest.raises(LookupError):
        async_to_sync(continue_run)(steps, run_id="r1", include_interrupted=True)
    assert async_to_sync(continue_run)(steps, run_id="r2") == []
    assert async_to_sync(steps.get_run)(run_id="r1") is None
    kept: RunRecord | None = async_to_sync(steps.get_run)(run_id="r2")
    assert kept is not None and kept.parent_run_id == "r1"


def _settled_long_ago() -> None:
    """A thread that waited on a page tool and was answered with no run, all of it old."""
    store = DefaultRunStore(clock=lambda: timezone.now() - _OLD)
    page = RunWaiting(kind="external", summary="read_page", tool_call_id="p1", destructive=False)
    _run("r1")
    async_to_sync(store.claim)("t1", "r1", request=authed_request(), lease=_NEW)
    async_to_sync(store.finish)(
        "t1", "r1", RunOutcome.WAITING, request=authed_request(), waiting=(page,)
    )
    assert async_to_sync(store.settle_waiting)("t1", "r1", ["p1"], request=authed_request())


def _resume() -> RunClaim:
    return async_to_sync(DefaultRunStore().claim)(
        "t1", "r2", request=authed_request(), lease=_NEW, resumes="r1"
    )


def test_a_pruned_run_of_a_settled_wait_cannot_be_claimed() -> None:
    _settled_long_ago()
    saved_at = StoredThreadRun.objects.values_list("updated_at", flat=True).get()

    assert _ONE_RUN in _prune()

    assert StoredThreadRun.objects.values_list("updated_at", flat=True).get() == saved_at
    with pytest.raises(RunNotParkedError):
        _resume()


def test_a_dry_run_leaves_a_settled_wait_resumable() -> None:
    _settled_long_ago()

    assert f"Would delete {_ONE_RUN}" in _prune("--dry-run")

    assert _resume().claimed


def test_a_row_that_is_not_idle_keeps_what_it_waits_on() -> None:
    """The store leaves no such row; the prune still writes to an idle one only."""
    _run("r1")
    _thread(status="failed", waiting=[])

    assert _ONE_RUN in _prune()

    assert StoredThreadRun.objects.values_list("waiting", flat=True).get() == []


def test_only_the_pruned_thread_of_that_owner_loses_its_settled_wait() -> None:
    _settled_long_ago()
    for owner_id, thread_id in (("7", "t2"), ("8", "t1")):
        StoredThreadRun.objects.create(
            owner_id=owner_id, thread_id=thread_id, status="idle", waiting=[]
        )

    assert _ONE_RUN in _prune()

    left = StoredThreadRun.objects.values_list("owner_id", "thread_id", "waiting")
    assert set((owner, thread, waiting is None) for owner, thread, waiting in left) == {
        ("7", "t1", True),
        ("7", "t2", False),
        ("8", "t1", False),
    }


def test_a_wait_that_cannot_be_ended_keeps_the_runs(monkeypatch: pytest.MonkeyPatch) -> None:
    _settled_long_ago()

    def fail(owner_id: str, thread_id: str) -> None:
        raise RuntimeError("no database")

    monkeypatch.setattr(agent_store_prune_runs, "_end_settled_wait", fail)
    with pytest.raises(RuntimeError, match="no database"):
        _prune()

    assert StoredRun.objects.filter(run_id="r1").exists()


def test_the_age_has_no_default() -> None:
    with pytest.raises(CommandError, match="--older-than"):
        call_command(COMMAND)
