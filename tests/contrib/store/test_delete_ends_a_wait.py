from __future__ import annotations

import threading
from datetime import timedelta
from typing import Any

import pytest
from asgiref.sync import async_to_sync
from django.db import connection, transaction
from django.db.models import Model
from django.utils import timezone

from django_spec_agents import ScopedConversationStore
from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.contrib.store.models import (
    StoredInboundMessage,
    StoredRun,
    StoredRunLog,
    StoredSnapshot,
    StoredStepEvent,
)
from django_spec_agents.persistence.run_not_parked_error import RunNotParkedError
from django_spec_agents.persistence.types.conversation import Conversation
from django_spec_agents.persistence.types.conversation_store import ConversationStore
from django_spec_agents.persistence.types.run_outcome import RunOutcome
from django_spec_agents.persistence.types.run_waiting import RunWaiting
from django_spec_agents.persistence.types.thread_run_state import ThreadRunState
from django_spec_agents.persistence.types.thread_run_status import ThreadRunStatus
from tests.request_helpers import authed_request

pytestmark = pytest.mark.django_db(transaction=True)

_LEASE = timedelta(minutes=5)
_TWO_WRITERS = pytest.mark.skipif(
    connection.vendor != "postgresql", reason="SQLite serialises its writers"
)
_NOW = timezone.now()
_RUN = {"run_id": "r1", "conversation_id": "t1"}
_WAITING = (
    RunWaiting(kind="approval", summary="delete_thing", tool_call_id="c1", destructive=True),
)


def _plain() -> ConversationStore:
    return DefaultConversationStore()


def _column(scope: str) -> ConversationStore:
    return DefaultConversationStore(scope=scope)


def _prefixed(scope: str) -> ConversationStore:
    return ScopedConversationStore(DefaultConversationStore(), scope=scope)


async def _save(store: ConversationStore, thread_id: str = "t1", *, pk: str = "7") -> None:
    message = {"role": "user", "content": "delete it"}
    await store.save(
        Conversation(thread_id=thread_id, messages=[message]), request=authed_request(pk)
    )


async def _park(thread_id: str = "t1", *, pk: str = "7", run_id: str = "r1") -> None:
    runs, request = DefaultRunStore(), authed_request(pk)
    await runs.claim(thread_id, run_id, request=request, lease=_LEASE)
    await runs.finish(thread_id, run_id, RunOutcome.WAITING, request=request, waiting=_WAITING)


async def _state(thread_id: str = "t1", *, pk: str = "7") -> ThreadRunState:
    state = await DefaultRunStore().get(thread_id, request=authed_request(pk))
    assert state is not None
    return state


async def _prune_in_two_days() -> int:
    later = timezone.now() + timedelta(days=2)
    return await DefaultRunStore(clock=lambda: later).prune()


@pytest.mark.parametrize("store", [_plain(), _column("a"), _prefixed("a")])
async def test_deleting_the_only_copy_ends_the_wait(store: ConversationStore) -> None:
    await _save(store)
    await _park()

    await store.delete("t1", request=authed_request())

    state = await _state()
    assert (state.status, state.reason, state.waiting) == (ThreadRunStatus.IDLE, None, ())
    assert not await StoredRunLog.objects.aexists()


async def test_a_held_call_of_a_deleted_thread_can_no_longer_be_resumed() -> None:
    await _save(_plain())
    await _park()
    await _plain().delete("t1", request=authed_request())

    with pytest.raises(RunNotParkedError):
        await DefaultRunStore().claim(
            "t1", "r2", request=authed_request(), lease=_LEASE, resumes="r1"
        )


@pytest.mark.parametrize("live", [False, True], ids=["an idle thread", "a resume given back later"])
async def test_a_settled_run_of_a_deleted_thread_can_no_longer_be_resumed(live: bool) -> None:
    runs, request = DefaultRunStore(), authed_request()
    page = RunWaiting(kind="external", summary="read", tool_call_id="p1", destructive=False)
    await _save(_plain())
    await runs.claim("t1", "r1", request=request, lease=_LEASE)
    await runs.finish("t1", "r1", RunOutcome.WAITING, request=request, waiting=(page,))
    assert await runs.settle_waiting("t1", "r1", ["p1"], request=request)
    if live:
        await runs.claim("t1", "r2", request=request, lease=_LEASE, resumes="r1")

    await _plain().delete("t1", request=request)

    if live:
        await runs.release("t1", "r2", request=request)
    with pytest.raises(RunNotParkedError):
        await runs.claim("t1", "r3", request=request, lease=_LEASE, resumes="r1")


@pytest.mark.parametrize(
    ("first", "last"),
    [
        (_column("a"), _column("b")),
        (_prefixed("a"), _prefixed("b")),
        (_column("a"), _prefixed("b")),
        (_prefixed("a"), _column("b")),
        (_plain(), _column("b")),
        (_prefixed("a"), _plain()),
    ],
)
async def test_only_the_last_copy_of_a_thread_ends_its_wait(
    first: ConversationStore, last: ConversationStore
) -> None:
    await _save(first)
    await _save(last)
    await _park()

    await first.delete("t1", request=authed_request())

    assert (await _state()).waiting == _WAITING
    assert await _prune_in_two_days() == 0

    await last.delete("t1", request=authed_request())

    assert (await _state()).status is ThreadRunStatus.IDLE
    assert not await StoredRunLog.objects.aexists()


async def test_a_thread_whose_id_only_ends_the_same_is_not_a_copy() -> None:
    await _save(_plain(), "not-t1")
    await _save(_plain())
    await _park()

    await _plain().delete("t1", request=authed_request())

    assert (await _state()).status is ThreadRunStatus.IDLE


async def test_with_no_scope_an_id_with_a_colon_ends_its_wait_and_that_of_what_follows_it() -> None:
    await _save(_plain(), "x:t1")
    await _park("x:t1", run_id="r1")
    await _park("t1", run_id="r2")

    await _plain().delete("x:t1", request=authed_request())

    assert (await _state("t1")).status is ThreadRunStatus.IDLE
    assert (await _state("x:t1")).status is ThreadRunStatus.IDLE


async def test_another_owners_thread_with_the_same_id_is_untouched() -> None:
    for pk in ("7", "8"):
        await _save(_plain(), pk=pk)
        await _park(pk=pk)

    await _plain().delete("t1", request=authed_request("7"))

    assert (await _state(pk="7")).status is ThreadRunStatus.IDLE
    assert (await _state(pk="8")).waiting == _WAITING


async def test_another_thread_of_the_owner_is_untouched() -> None:
    await _save(_plain())
    await _park("t2")

    await _plain().delete("t1", request=authed_request())

    assert (await _state("t2")).waiting == _WAITING


async def test_a_release_after_the_delete_does_not_put_the_wait_back() -> None:
    runs, request = DefaultRunStore(), authed_request()
    await _save(_plain())
    await _park()
    await runs.claim("t1", "r2", request=request, lease=_LEASE, resumes="r1")

    await _plain().delete("t1", request=request)

    state = await _state()
    assert (state.status, state.active_run_id) == (ThreadRunStatus.RUNNING, "r2")
    assert await runs.release("t1", "r2", request=request)
    state = await _state()
    assert (state.status, state.waiting, state.last_run_id) == (ThreadRunStatus.IDLE, (), "r1")
    assert not await StoredRunLog.objects.aexists()


async def test_a_delete_that_matches_no_thread_ends_no_wait() -> None:
    await _park()

    await _plain().delete("t1", request=authed_request())

    assert (await _state()).waiting == _WAITING


class _Refusing(DefaultConversationStore):
    def conversation_deleted(self, thread_id: str, owner_id: str | None) -> None:
        raise ValueError("refused")


async def test_a_hook_that_raises_keeps_the_wait() -> None:
    await _save(_plain())
    await _park()

    with pytest.raises(ValueError, match="refused"):
        await _Refusing().delete("t1", request=authed_request())

    assert (await _state()).waiting == _WAITING
    assert await _plain().load("t1", request=authed_request()) is not None


@pytest.mark.parametrize("outcome", [RunOutcome.COMPLETED, RunOutcome.ERROR])
async def test_a_thread_that_does_not_wait_keeps_its_status(outcome: RunOutcome) -> None:
    runs, request = DefaultRunStore(), authed_request()
    await _save(_plain())
    await runs.claim("t1", "r1", request=request, lease=_LEASE)
    await runs.finish("t1", "r1", outcome, request=request)
    before = await _state()

    await _plain().delete("t1", request=request)

    assert await _state() == before


class _Slow(DefaultConversationStore):
    """Stops after its delete, before the commit, until ``resume`` is set."""

    reached, resume = threading.Event(), threading.Event()

    def _remove(self, thread_id: str, owner_id: str | None) -> None:
        with transaction.atomic():
            super()._remove(thread_id, owner_id)
            self.reached.set()
            assert self.resume.wait(timeout=10)


def _delete_two_copies_at_once() -> None:
    """The second delete starts while the first is done and not committed, and has to wait."""
    _Slow.reached.clear()
    _Slow.resume.clear()
    failures: list[BaseException] = []

    def remove(store: DefaultConversationStore) -> None:
        try:
            store._remove("t1", "7")
        except BaseException as error:
            failures.append(error)
        finally:
            connection.close()

    first = threading.Thread(target=remove, args=(_Slow(scope="a"),))
    second = threading.Thread(target=remove, args=(DefaultConversationStore(scope="b"),))
    first.start()
    assert _Slow.reached.wait(timeout=10)
    second.start()
    second.join(timeout=0.5)
    waited = second.is_alive()
    _Slow.resume.set()
    first.join()
    second.join()

    assert (waited, failures) == (True, [])


@_TWO_WRITERS
def test_two_copies_deleted_at_once_end_the_wait() -> None:
    for scope in ("a", "b"):
        async_to_sync(_save)(_column(scope))
    async_to_sync(_park)()

    _delete_two_copies_at_once()

    assert async_to_sync(_state)().status is ThreadRunStatus.IDLE


@_TWO_WRITERS
@pytest.mark.parametrize("with_run_store", [True, False])
def test_two_copies_deleted_at_once_leave_no_step(with_run_store: bool) -> None:
    for scope in ("a", "b"):
        async_to_sync(_save)(_column(scope))
    if with_run_store:
        runs, request = DefaultRunStore(), authed_request()
        async_to_sync(runs.claim)("t1", "r1", request=request, lease=_LEASE)
        async_to_sync(runs.finish)("t1", "r1", RunOutcome.COMPLETED, request=request)
    now = timezone.now()
    for run_id in ("r1", "r2"):
        ids = {"owner_id": "7", "run_id": run_id, "conversation_id": "t1"}
        StoredRun.objects.create(**ids, started_at=now)
        StoredSnapshot.objects.create(**ids, step_index=0, timestamp=now)

    _delete_two_copies_at_once()

    assert not StoredRun.objects.exists()
    assert not StoredSnapshot.objects.exists()


@_TWO_WRITERS
@pytest.mark.parametrize(
    ("model", "fields"),
    [
        (StoredRun, {**_RUN, "started_at": _NOW}),
        (StoredSnapshot, {**_RUN, "step_index": 0, "timestamp": _NOW}),
        (StoredStepEvent, {**_RUN, "step_index": 0, "timestamp": _NOW}),
        (StoredRunLog, {"run_id": "r1", "thread_id": "t1", "started_at": _NOW, "updated_at": _NOW}),
        (StoredInboundMessage, {"thread_id": "t1", "kind": "user"}),
    ],
)
def test_two_copies_deleted_at_once_leave_no_row_of_a_thread_with_one_kind_of_row(
    model: type[Model], fields: dict[str, Any]
) -> None:
    for scope in ("a", "b"):
        async_to_sync(_save)(_column(scope))
    model.objects.create(owner_id="7", **fields)

    _delete_two_copies_at_once()

    assert not model.objects.exists()
