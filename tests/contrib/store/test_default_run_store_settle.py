from __future__ import annotations

import threading
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from io import StringIO
from time import monotonic, sleep
from typing import Any

import pytest
from asgiref.sync import async_to_sync, sync_to_async
from django.core.management import call_command
from django.db import connection, transaction
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from pydantic_ai.messages import ModelRequest, UserPromptPart
from pydantic_ai_harness.step_persistence import ContinuableSnapshot

from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.contrib.store.default_step_store import DefaultStepStore
from django_spec_agents.contrib.store.models import (
    StoredRunEvent,
    StoredRunLog,
    StoredThreadRun,
)
from django_spec_agents.persistence.anonymous_operation_error import AnonymousOperationError
from django_spec_agents.persistence.run_not_parked_error import RunNotParkedError
from django_spec_agents.persistence.types.run_claim import RunClaim
from django_spec_agents.persistence.types.run_outcome import RunOutcome
from django_spec_agents.persistence.types.run_waiting import RunWaiting
from django_spec_agents.persistence.types.thread_run_state import ThreadRunState
from django_spec_agents.persistence.types.thread_run_status import ThreadRunStatus
from tests.request_helpers import anonymous_request, authed_request

pytestmark = pytest.mark.django_db(transaction=True)

_T0 = datetime(2026, 1, 1, tzinfo=UTC)
_LEASE = timedelta(seconds=30)
_PAGE = RunWaiting(kind="external", summary="read_page", tool_call_id="p1", destructive=False)
_PAGE_2 = RunWaiting(kind="external", summary="scroll", tool_call_id="p2", destructive=False)
_APPROVAL = RunWaiting(kind="approval", summary="delete", tool_call_id="a1", destructive=True)
_QUESTION = RunWaiting(kind="question", summary="ask", tool_call_id="q1", destructive=False)

_needs_two_writers = pytest.mark.skipif(
    connection.vendor != "postgresql", reason="SQLite has no row for a second writer to wait on"
)


@pytest.fixture
def store() -> DefaultRunStore:
    return DefaultRunStore(clock=lambda: _T0)


async def _claim(
    store: DefaultRunStore, run_id: str, *, resumes: str | None = None, pk: str = "7"
) -> RunClaim:
    return await store.claim(
        "t1", run_id, request=authed_request(pk), lease=_LEASE, resumes=resumes
    )


async def _parked(store: DefaultRunStore, *calls: RunWaiting, pk: str = "7") -> None:
    await _claim(store, "r1", pk=pk)
    request = authed_request(pk)
    assert await store.finish("t1", "r1", RunOutcome.WAITING, request=request, waiting=calls)


async def _settle(store: DefaultRunStore, *calls: str, run_id: str = "r1") -> bool:
    return await store.settle_waiting("t1", run_id, calls, request=authed_request())


async def _state(store: DefaultRunStore, pk: str = "7") -> ThreadRunState:
    state = await store.get("t1", request=authed_request(pk))
    assert state is not None
    return state


async def test_a_thread_that_waited_on_page_tools_only_is_idle(store: DefaultRunStore) -> None:
    await _parked(store, _PAGE, _PAGE_2)

    assert await _settle(store, "p1", "p2")

    state = await _state(store)
    assert (state.status, state.reason, state.waiting) == (ThreadRunStatus.IDLE, None, ())
    assert (state.active_run_id, state.last_run_id) == (None, "r1")


async def test_a_page_call_with_no_result_yet_keeps_the_thread_waiting(
    store: DefaultRunStore,
) -> None:
    await _parked(store, _PAGE, _PAGE_2)

    assert await _settle(store, "p1")

    state = await _state(store)
    assert (state.status, state.waiting) == (ThreadRunStatus.WAITING, (_PAGE_2,))


@pytest.mark.parametrize("asked", [_APPROVAL, _QUESTION], ids=["approval", "question"])
async def test_what_a_person_answers_is_still_waited_on(
    store: DefaultRunStore, asked: RunWaiting
) -> None:
    await _parked(store, asked, _PAGE)

    assert await _settle(store, "p1", asked.tool_call_id)

    state = await _state(store)
    assert (state.status, state.waiting) == (ThreadRunStatus.WAITING, (asked,))
    assert state.last_run_id == "r1"


@pytest.mark.parametrize("calls", [("a1",), ("unknown",), ()])
async def test_with_no_page_call_to_drop_it_says_so_and_changes_nothing(
    store: DefaultRunStore, calls: tuple[str, ...]
) -> None:
    await _parked(store, _APPROVAL, _PAGE)
    before = await StoredThreadRun.objects.values().aget()

    assert not await _settle(store, *calls)

    assert await StoredThreadRun.objects.values().aget() == before


async def test_a_call_settled_twice_is_dropped_once(store: DefaultRunStore) -> None:
    await _parked(store, _PAGE, _PAGE_2)

    assert await _settle(store, "p1")
    assert not await _settle(store, "p1")


async def test_nothing_changes_while_a_run_holds_the_thread(store: DefaultRunStore) -> None:
    await _parked(store, _PAGE)
    await _claim(store, "r2", resumes="r1")
    before = await StoredThreadRun.objects.values().aget()

    assert not await _settle(store, "p1")
    assert not await _settle(store, "p1", run_id="r2")

    assert await StoredThreadRun.objects.values().aget() == before


async def test_nothing_changes_when_another_run_came_last(store: DefaultRunStore) -> None:
    await _parked(store, _PAGE)
    await _claim(store, "r2")
    request = authed_request()
    await store.finish("t1", "r2", RunOutcome.WAITING, request=request, waiting=(_PAGE,))
    before = await StoredThreadRun.objects.values().aget()

    assert not await _settle(store, "p1")

    assert await StoredThreadRun.objects.values().aget() == before


async def test_an_unknown_thread_stays_unknown(store: DefaultRunStore) -> None:
    assert not await _settle(store, "p1")

    assert await store.get("t1", request=authed_request()) is None


async def test_another_owner_s_thread_is_left_alone(store: DefaultRunStore) -> None:
    await _parked(store, _PAGE, pk="8")

    assert not await _settle(store, "p1")

    assert (await _state(store, "8")).waiting == (_PAGE,)


async def test_an_anonymous_request_is_refused(store: DefaultRunStore) -> None:
    with pytest.raises(AnonymousOperationError):
        await store.settle_waiting("t1", "r1", ["p1"], request=anonymous_request())


async def test_a_settled_run_is_resumed_once(store: DefaultRunStore) -> None:
    await _parked(store, _PAGE)
    await _settle(store, "p1")

    assert await _claim(store, "r2", resumes="r1") == RunClaim(claimed=True, active_run_id="r2")

    with pytest.raises(RunNotParkedError) as raised:
        await _claim(store, "r3", resumes="r1")
    assert raised.value.active_run_id == "r2"
    await store.finish("t1", "r2", RunOutcome.COMPLETED, request=authed_request())
    with pytest.raises(RunNotParkedError):
        await _claim(store, "r3", resumes="r2")


async def test_a_partly_settled_run_is_still_resumed(store: DefaultRunStore) -> None:
    await _parked(store, _APPROVAL, _PAGE)
    await _settle(store, "p1")

    assert (await _claim(store, "r2", resumes="r1")).claimed


async def test_a_resume_of_another_run_than_the_settled_one_is_refused(
    store: DefaultRunStore,
) -> None:
    await _parked(store, _PAGE)
    await _settle(store, "p1")

    with pytest.raises(RunNotParkedError):
        await _claim(store, "r2", resumes="r0")


async def test_a_resume_given_back_leaves_the_thread_settled_and_resumable(
    store: DefaultRunStore,
) -> None:
    await _parked(store, _PAGE)
    await _settle(store, "p1")
    await _claim(store, "r2", resumes="r1")

    assert await store.release("t1", "r2", request=authed_request())

    state = await _state(store)
    assert (state.status, state.waiting, state.last_run_id) == (ThreadRunStatus.IDLE, (), "r1")
    assert (await _claim(store, "r3", resumes="r1")).claimed


async def test_a_run_that_resumes_nothing_takes_a_settled_thread(store: DefaultRunStore) -> None:
    await _parked(store, _PAGE)
    await _settle(store, "p1")

    assert (await _claim(store, "r2")).claimed


async def test_a_settled_thread_no_longer_keeps_its_logs(store: DefaultRunStore) -> None:
    await _parked(store, _PAGE)
    later = DefaultRunStore(clock=lambda: _T0 + timedelta(days=2))
    assert await later.prune() == 0

    await _settle(store, "p1")

    assert await later.prune() == 1
    assert (await _claim(store, "r2", resumes="r1")).claimed


@pytest.mark.parametrize("by_command", [False, True], ids=["prune", "command"])
async def test_a_settled_run_is_resumed_once_after_its_logs_are_pruned(by_command: bool) -> None:
    store, request = DefaultRunStore(), authed_request()
    await _parked(store, _PAGE)
    await store.append("r1", [{"type": "TEXT"}], request=request)
    await DefaultStepStore(request).save_snapshot(
        ContinuableSnapshot(
            run_id="r1",
            step_index=1,
            messages=[ModelRequest(parts=[UserPromptPart(content="read the page")])],
            conversation_id="t1",
            timestamp=timezone.now(),
        )
    )
    assert await _settle(store, "p1")
    await StoredRunLog.objects.aupdate(updated_at=timezone.now() - timedelta(days=2))

    if by_command:
        await sync_to_async(call_command)("agent_store_prune_run_logs", stdout=StringIO())
    else:
        assert await store.prune() == 1

    assert not await StoredRunLog.objects.aexists()
    assert not await StoredRunEvent.objects.aexists()
    snapshot = await DefaultStepStore(request).latest_snapshot(run_id="r1")
    assert snapshot is not None and snapshot.messages
    assert await _claim(store, "r2", resumes="r1") == RunClaim(claimed=True, active_run_id="r2")
    assert await store.append("r2", [{"type": "TEXT"}], request=request) is not None
    assert await store.finish("t1", "r2", RunOutcome.COMPLETED, request=request)
    with pytest.raises(RunNotParkedError):
        await _claim(store, "r3", resumes="r1")


async def test_the_calls_left_keep_what_a_newer_version_stored(store: DefaultRunStore) -> None:
    await _parked(store, _APPROVAL, _PAGE)
    row = await StoredThreadRun.objects.aget()
    row.waiting[0]["from_a_newer_version"] = 1
    await row.asave()

    await _settle(store, "p1")

    row = await StoredThreadRun.objects.aget()
    assert [call["from_a_newer_version"] for call in row.waiting] == [1]


def test_it_takes_the_row_before_it_reads_the_calls(store: DefaultRunStore) -> None:
    async_to_sync(_parked)(store, _PAGE)

    with CaptureQueriesContext(connection) as queries:
        assert async_to_sync(_settle)(store, "p1")

    table = StoredThreadRun._meta.db_table
    statements = [q["sql"] for q in queries.captured_queries if table in q["sql"]]
    assert [sql.split()[0] for sql in statements] == ["UPDATE", "SELECT", "UPDATE"]
    condition = statements[0].split("WHERE")[1]
    assert '"status" = ' in condition
    assert '"last_run_id" = ' in condition


def test_a_held_thread_is_refused_by_the_one_update(store: DefaultRunStore) -> None:
    async_to_sync(_claim)(store, "r1")

    with CaptureQueriesContext(connection) as queries:
        assert not async_to_sync(_settle)(store, "p1")

    table = StoredThreadRun._meta.db_table
    statements = [q["sql"] for q in queries.captured_queries if table in q["sql"]]
    assert [sql.split()[0] for sql in statements] == ["UPDATE"]


@override_settings(DATABASE_ROUTERS=["tests.contrib.store.reads_elsewhere.ReadsElsewhere"])
def test_the_calls_are_read_where_they_are_written(store: DefaultRunStore) -> None:
    StoredThreadRun.objects.using("default").create(
        owner_id="7",
        thread_id="t1",
        status=ThreadRunStatus.WAITING,
        last_run_id="r1",
        waiting=[{"kind": "external", "summary": "s", "tool_call_id": "p1", "destructive": False}],
    )

    assert async_to_sync(_settle)(store, "p1")


def _while_held(first: Callable[[], Any], second: Callable[[], Any]) -> tuple[Any, Any]:
    """Both answers, with ``second`` blocked on the row ``first`` wrote and had not committed."""
    answers: list[Any] = []

    def run() -> None:
        try:
            answers.append(second())
        finally:
            connection.close()

    other = threading.Thread(target=run)
    with transaction.atomic():
        answer = first()
        other.start()
        deadline = monotonic() + 30
        while not _someone_waits():
            assert monotonic() < deadline, "the second writer never waited for the first"
            sleep(0.01)
    other.join(timeout=30)
    return answer, answers[0]


def _someone_waits() -> bool:
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT EXISTS (SELECT 1 FROM pg_locks l JOIN pg_stat_activity a USING (pid)"
            " WHERE NOT l.granted AND a.datname = current_database())"
        )
        return cursor.fetchone()[0]


@_needs_two_writers
def test_two_callers_that_settle_different_calls_lose_neither(store: DefaultRunStore) -> None:
    async_to_sync(_parked)(store, _PAGE, _PAGE_2)

    answers = _while_held(
        lambda: async_to_sync(_settle)(store, "p1"), lambda: async_to_sync(_settle)(store, "p2")
    )

    assert answers == (True, True)
    state = async_to_sync(_state)(store)
    assert (state.status, state.waiting) == (ThreadRunStatus.IDLE, ())


@_needs_two_writers
@pytest.mark.parametrize("resumes", ["r1", None], ids=["resume", "start"])
def test_a_claim_that_lands_first_wins(store: DefaultRunStore, resumes: str | None) -> None:
    async_to_sync(_parked)(store, _PAGE)

    claim, settled = _while_held(
        lambda: async_to_sync(_claim)(store, "r2", resumes=resumes),
        lambda: async_to_sync(_settle)(store, "p1"),
    )

    assert (claim.claimed, settled) == (True, False)
    state = async_to_sync(_state)(store)
    assert (state.status, state.active_run_id) == (ThreadRunStatus.RUNNING, "r2")


@_needs_two_writers
@pytest.mark.parametrize("resumes", ["r1", None], ids=["resume", "start"])
def test_a_claim_that_waits_for_a_settle_wins_too(
    store: DefaultRunStore, resumes: str | None
) -> None:
    async_to_sync(_parked)(store, _PAGE)

    settled, claim = _while_held(
        lambda: async_to_sync(_settle)(store, "p1"),
        lambda: async_to_sync(_claim)(store, "r2", resumes=resumes),
    )

    assert (settled, claim.claimed) == (True, True)
    assert async_to_sync(_state)(store).active_run_id == "r2"
