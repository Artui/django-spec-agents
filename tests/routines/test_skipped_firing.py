from __future__ import annotations

import logging
from collections.abc import Sequence
from datetime import timedelta
from typing import Any

import pytest
from django.contrib.auth.base_user import AbstractBaseUser
from django_service_specs import NotPermitted, ServiceError

from django_spec_agents.headless.types.firing_state import FiringState
from django_spec_agents.persistence.types.run_outcome import RunOutcome
from django_spec_agents.routines import (
    RoutineFiringRefusedError,
    RoutineFiringSkippedError,
    RoutineSweep,
    SweepResult,
    authorize_firing,
    due_routines,
)
from django_spec_agents.routines.run_agent_spec import run_agent_spec
from tests.headless.task_worker import TaskWorker
from tests.routines.firing import AgentRunner
from tests.routines.sweeping import RecordingQueue, routine, utc
from tests.routines.testapp.models import OwnRoutinesPolicy, TeamRoutine

pytestmark = pytest.mark.django_db(transaction=True)

FIRE = "run_routine"
# 2026-11-16 is a Monday.
MONDAY_8 = utc(2026, 11, 16, 8)
TUESDAY_8 = utc(2026, 11, 17, 8)
WEDNESDAY_8 = utc(2026, 11, 18, 8)
SPENT = "The team's budget for this month is spent."


class ScriptedPolicy(OwnRoutinesPolicy):
    """Answers `can_run` from `answers` in turn, then as its base; a string is a skip's reason."""

    def __init__(self) -> None:
        self.answers: list[bool | str] = []

    def can_run(self, chain: Sequence[Any], routine: TeamRoutine) -> bool:
        answer = self.answers.pop(0) if self.answers else super().can_run(chain, routine)
        if isinstance(answer, str):
            raise RoutineFiringSkippedError(answer)
        return answer


@pytest.fixture
def scripted(monkeypatch: pytest.MonkeyPatch) -> ScriptedPolicy:
    policy = ScriptedPolicy()
    monkeypatch.setattr(TeamRoutine, "routine_policy", classmethod(lambda cls: policy))
    return policy


@pytest.fixture
def runner() -> AgentRunner:
    return AgentRunner(model=None)


@pytest.fixture
def worker(runner: AgentRunner) -> TaskWorker:
    return TaskWorker({FIRE: run_agent_spec(TeamRoutine, runner, timeout=30.0)}, lambda: MONDAY_8)


def _sweep(queue: Any, now: Any) -> SweepResult:
    return due_routines(TeamRoutine, RoutineSweep(queue, FIRE), now=now)


def _kept(fired: TeamRoutine) -> tuple[Any, ...]:
    fired.refresh_from_db()
    return fired.enabled, fired.next_fire_at, fired.paused_reason


def test_a_skipped_firing_leaves_the_routine_on_and_moves_it_to_the_next(
    member: AbstractBaseUser, scripted: ScriptedPolicy, caplog: pytest.LogCaptureFixture
) -> None:
    queue = RecordingQueue()
    due = routine(member, MONDAY_8, last_run_id="run-0", last_thread_id="t-0")
    scripted.answers = [SPENT]

    with caplog.at_level(logging.INFO, logger="django_spec_agents.routines.due_routines"):
        result = _sweep(queue, MONDAY_8 + timedelta(minutes=1))

    assert _kept(due) == (True, TUESDAY_8, "")
    assert result == SweepResult(skipped=[due.pk])
    assert queue.enqueued == []
    assert (due.last_run_id, due.last_thread_id) == ("run-0", "t-0")
    assert SPENT in caplog.text
    assert _sweep(queue, TUESDAY_8).fired == [due.pk]


def test_a_plain_no_still_pauses(member: AbstractBaseUser, scripted: ScriptedPolicy) -> None:
    due = routine(member, MONDAY_8)
    scripted.answers = [False]

    result = _sweep(RecordingQueue(), MONDAY_8)

    assert _kept(due) == (False, None, "Its principal may no longer run it.")
    assert result == SweepResult(paused=[due.pk])


def test_a_skip_at_the_enqueue_itself_is_a_skip_and_not_a_failure(
    member: AbstractBaseUser, scripted: ScriptedPolicy, worker: TaskWorker
) -> None:
    due = routine(member, MONDAY_8)
    scripted.answers = [True, SPENT]

    result = _sweep(worker, MONDAY_8)

    assert _kept(due) == (True, TUESDAY_8, "")
    assert result == SweepResult(skipped=[due.pk])
    assert (worker.rows, due.last_run_id) == ({}, None)


class _RefusingQueue(RecordingQueue):
    def enqueue(self, *args: Any, **kwargs: Any) -> str:
        raise RoutineFiringRefusedError("The queue is closed.")


def test_a_refusal_the_queue_raises_at_the_enqueue_is_retried_and_does_not_pause(
    member: AbstractBaseUser,
) -> None:
    due = routine(member, MONDAY_8)

    result = _sweep(_RefusingQueue(), MONDAY_8)

    assert _kept(due) == (True, MONDAY_8, "")
    assert result == SweepResult(failed=[due.pk])


def test_a_skip_on_the_worker_does_not_pause_the_routine_at_the_next_sweep(
    member: AbstractBaseUser, scripted: ScriptedPolicy, worker: TaskWorker, runner: AgentRunner
) -> None:
    due = routine(member, MONDAY_8)
    assert _sweep(worker, MONDAY_8).fired == [due.pk]
    scripted.answers = [SPENT]
    worker.run("1")
    assert runner.calls == []

    result = _sweep(worker, TUESDAY_8)

    assert _kept(due) == (True, WEDNESDAY_8, "")
    assert result == SweepResult(fired=[due.pk])
    row = worker.rows["1"]
    assert (row.state, row.refusal) == ("REFUSED", SPENT)
    assert worker.state("1") is FiringState.FINISHED
    assert worker.outcome("1") is RunOutcome.ERROR


def test_a_plain_no_on_the_worker_still_pauses_at_the_next_sweep(
    member: AbstractBaseUser, scripted: ScriptedPolicy, worker: TaskWorker
) -> None:
    due = routine(member, MONDAY_8)
    _sweep(worker, MONDAY_8)
    scripted.answers = [False]
    worker.run("1")

    result = _sweep(worker, TUESDAY_8)

    assert _kept(due)[:2] == (False, None)
    assert result == SweepResult(paused=[due.pk])


def test_run_now_is_answered_with_the_reason_and_fires_nothing(
    member: AbstractBaseUser, scripted: ScriptedPolicy, worker: TaskWorker
) -> None:
    fired = routine(member, TUESDAY_8)
    params = {"routine_id": fired.pk, "thread_id": "t"}
    scripted.answers = [SPENT, SPENT]

    with pytest.raises(RoutineFiringRefusedError) as refused:
        authorize_firing(scripted, fired)
    with pytest.raises(ServiceError) as at_enqueue:
        worker.enqueue(FIRE, params, actor=member)

    assert (str(refused.value), str(at_enqueue.value)) == (SPENT, SPENT)
    assert worker.rows == {}
    assert _kept(fired) == (True, TUESDAY_8, "")


def test_a_skip_is_told_to_the_owner_alone(
    member: AbstractBaseUser, other: AbstractBaseUser, scripted: ScriptedPolicy, worker: TaskWorker
) -> None:
    fired = routine(member, TUESDAY_8)
    scripted.answers = [SPENT]

    with pytest.raises(NotPermitted) as refused:
        worker.enqueue(FIRE, {"routine_id": fired.pk, "thread_id": "t"}, actor=other)

    assert SPENT not in str(refused.value)


def test_a_skip_needs_a_reason() -> None:
    with pytest.raises(TypeError, match="reason"):
        RoutineFiringSkippedError()  # ty: ignore[missing-argument]
