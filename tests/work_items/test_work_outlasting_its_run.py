from __future__ import annotations

import asyncio
import sys
import threading
import time
from collections.abc import Callable
from contextlib import nullcontext, suppress
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

import pytest
from asgiref.sync import async_to_sync, sync_to_async
from django.db import OperationalError
from django.db.models import F
from django.db.models.query import QuerySet
from django.utils import timezone
from django_service_specs import PrincipalUnavailable, kernel_spec
from pydantic_ai import Agent
from pydantic_ai.exceptions import RunTimedOut
from pydantic_ai.messages import ModelResponse, TextPart
from pydantic_ai.models.function import FunctionModel
from pydantic_ai.toolsets import ApprovalRequiredToolset, FunctionToolset

from django_spec_agents.child_sessions.first_run import FIRST_RUN
from django_spec_agents.child_sessions.report_refusal import report_refusal
from django_spec_agents.child_sessions.types.inbound_kind import InboundKind
from django_spec_agents.child_sessions.wake_thread import wake_thread
from django_spec_agents.child_sessions.waking_inbound_queue import WakingInboundQueue
from django_spec_agents.contrib.store.default_inbound_queue import DefaultInboundQueue
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.headless.types.headless_start import HeadlessStart
from django_spec_agents.headless.types.run_stop import RunStop
from django_spec_agents.persistence.types.conversation import Conversation
from django_spec_agents.persistence.types.run_outcome import RunOutcome
from django_spec_agents.persistence.types.run_waiting import RunWaiting
from django_spec_agents.persistence.types.thread_ref import ThreadRef
from django_spec_agents.testing import tool_calling_model
from django_spec_agents.work_items.enqueue_work import enqueue_work
from django_spec_agents.work_items.run_work_item import _ItemRun, run_work_item
from django_spec_agents.work_items.settle_stranded_work import settle_stranded_work
from django_spec_agents.work_items.types.work_dispatch import WorkDispatch
from django_spec_agents.work_items.work_refused_error import WorkRefusedError
from tests.headless.task_worker import TaskWorker
from tests.named_agents.testapp.models import CLOSED, TeamAgent, TeamPolicy, TeamWork
from tests.work_items.runner import StoreRunner, request_of

pytestmark = pytest.mark.django_db(transaction=True)

CHAT = ThreadRef("chat", "main")
JOB: ContextVar[list[asyncio.Task[Any]] | None] = ContextVar("job", default=None)


@dataclass
class JobRunner(StoreRunner):
    """django-ag-ui 0.124.0's waiting: ``run_to_first_stop`` returns once every run started inside
    it has ended, and ``start`` outside one leaves its run on the caller's loop."""

    replies: list[str] = field(default_factory=list)
    read: list[list[str]] = field(default_factory=list)
    reads: bool = False
    while_replying: Callable[[], Any] = lambda: None
    once_stopped: Callable[[], Any] = lambda: None
    then_says: Any = None
    runs_twice: bool = False
    queued: bool = False

    async def start(
        self, agent_id: str, prompt: str, principal: Any, **kwargs: Any
    ) -> HeadlessStart:
        await super().start(agent_id, prompt, principal, **kwargs)
        if not self.queued:
            task = asyncio.create_task(self._reply(kwargs["thread_id"], principal))
            job = JOB.get()
            if job is not None:
                job.append(task)
        return HeadlessStart(kwargs["thread_id"], "reply")

    async def run_to_first_stop(
        self, agent_id: str, prompt: str, principal: Any, **kwargs: Any
    ) -> RunStop:
        job: list[asyncio.Task[Any]] = []
        token = JOB.set(job)
        try:
            if agent_id == CHAT.scope:
                await self._reply(kwargs["thread_id"], principal)
                return RunStop(kwargs["thread_id"], "reply", RunOutcome.COMPLETED)
            stop = await self._own(agent_id, prompt, principal, **kwargs)
            while job:
                await asyncio.wait({job.pop()})
            await sync_to_async(self.once_stopped)()
            if isinstance(self.then_says, Exception):
                raise self.then_says
            return self.then_says or stop
        finally:
            JOB.reset(token)

    async def _own(self, agent_id: str, prompt: str, principal: Any, **kwargs: Any) -> RunStop:
        """The run's end as a stop: ag-ui's runner raises none of a run's own errors."""
        run = super().run_to_first_stop
        try:
            if self.runs_twice:
                with suppress(PrincipalUnavailable):
                    await run(agent_id, prompt, principal, **kwargs)
            return await run(agent_id, prompt, principal, **kwargs)
        except asyncio.CancelledError:
            outcome = RunOutcome.CANCELLED
        except RunTimedOut:
            outcome = RunOutcome.TIMED_OUT
        except Exception:
            outcome = RunOutcome.ERROR
        return RunStop(kwargs["thread_id"], "r", outcome)

    async def _reply(self, thread_id: str, user: Any) -> None:
        request, runs, run_id = request_of(user), DefaultRunStore(), f"reply-{len(self.read)}"
        await runs.claim(thread_id, run_id, request=request, lease=timedelta(minutes=1))
        await asyncio.sleep(0.05)
        inbox, thread = DefaultInboundQueue(), ThreadRef(thread_id, "main")
        mail = await inbox.take(thread, run_id, request=request, lease=timedelta(minutes=1))
        self.read.append([message.kind.value for message in mail])
        if self.reads:
            await inbox.ack(thread, [message.id for message in mail], request=request)
        await inbox.release(thread, run_id, request=request)
        await sync_to_async(self.while_replying)()
        messages = [{"id": "a1", "role": "assistant", "content": "Told."}]
        await self.store("main").save(Conversation(thread_id, messages), request=request_of(user))
        self.replies.append(thread_id)
        await runs.finish(thread_id, run_id, RunOutcome.COMPLETED, request=request)


@pytest.fixture
def runner(db: None) -> JobRunner:
    says_done = FunctionModel(lambda *_: ModelResponse([TextPart("done")]))
    return JobRunner({"support": (says_done, ())})


@pytest.fixture
def queue(runner: JobRunner) -> WakingInboundQueue:
    return WakingInboundQueue(DefaultInboundQueue(), runner, DefaultRunStore(), 60.0)


@pytest.fixture(autouse=True)
def reports_wake(monkeypatch: pytest.MonkeyPatch, queue: WakingInboundQueue) -> None:
    monkeypatch.setattr("tests.work_items.runner.DefaultInboundQueue", lambda: queue)


def _queue(ana: Any) -> TeamWork:
    return enqueue_work(TeamWork, "triage", "Go.", [("user", ana.pk)], parent=CHAT)


def _dispatch(runner: Any, queue: Any, item: TeamWork, ana: Any) -> RunStop:
    """As a worker does it: on a loop that closes, and cancels what it left, behind the job."""
    spec: Any = kernel_spec(run_work_item(TeamWork, runner, timeout=5.0, queue=queue))
    try:
        return async_to_sync(spec.service)(user=ana, data=WorkDispatch(work_item_id=item.pk))
    finally:
        item.refresh_from_db()


def _reports(ana: Any) -> list[str]:
    pending = async_to_sync(DefaultInboundQueue().pending)(CHAT, request=request_of(ana))
    return [message.body["outcome"] for message in pending]


def _stored_reply(runner: JobRunner, ana: Any) -> list[Any]:
    stored = async_to_sync(runner.store("main").load)("chat", request=request_of(ana))
    return [] if stored is None else [message["content"] for message in stored.messages]


class _Sweep:
    """The scheduler's sweep, once the job has run past its limit."""

    def __init__(self, queue: Any) -> None:
        self.queue = queue
        self.settled: list[Any] = []
        self.states: list[str] = []

    def __call__(self) -> None:
        TeamWork.objects.update(started_at=F("started_at") - timedelta(seconds=66))
        self.settled += settle_stranded_work(TeamWork, timeout=5.0, queue=self.queue)
        self.states += TeamWork.objects.values_list("state", flat=True)


def test_work_that_finished_is_done_though_its_job_outlasts_the_limit(
    worker: TaskWorker, runner: JobRunner, queue: Any, triage: TeamAgent, ana: Any
) -> None:
    runner.while_replying = sweep = _Sweep(queue)
    item = _queue(ana)

    stop = _dispatch(runner, queue, item, ana)

    assert (item.state, item.reason, stop.outcome) == ("done", "", "completed")
    assert (sweep.settled, sweep.states) == ([], ["done"])
    assert _reports(ana) == ["ok"]
    assert _stored_reply(runner, ana) == ["Told."]


def test_an_items_end_is_recorded_before_its_parent_is_told(
    worker: TaskWorker,
    runner: JobRunner,
    queue: Any,
    triage: TeamAgent,
    ana: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    states: list[str] = []

    async def told(*_: Any, **__: Any) -> int:
        states.extend([state async for state in TeamWork.objects.values_list("state", flat=True)])
        return 1

    monkeypatch.setattr(queue.queue, "enqueue", told)

    _dispatch(runner, queue, _queue(ana), ana)

    assert states == ["done"]


def test_work_delivered_again_while_its_job_goes_on_presents_its_end(
    worker: TaskWorker, runner: JobRunner, queue: Any, triage: TeamAgent, ana: Any
) -> None:
    item, again = _queue(ana), []

    def deliver() -> None:
        TeamWork.objects.update(started_at=F("started_at") - timedelta(seconds=66))
        again.append(_dispatch(runner, queue, item, ana).outcome)

    runner.while_replying = deliver
    _dispatch(runner, queue, item, ana)

    assert (again, item.state, _reports(ana)) == (["completed"], "done", ["ok"])


@pytest.mark.parametrize("broken", [False, True], ids=["refused", "check-raises"])
def test_the_reply_to_work_the_worker_did_not_run_is_finished_and_stored(
    worker: TaskWorker,
    runner: JobRunner,
    queue: Any,
    triage: TeamAgent,
    ana: Any,
    monkeypatch: pytest.MonkeyPatch,
    broken: bool,
) -> None:
    item = _queue(ana)
    if broken:
        monkeypatch.setattr(TeamPolicy, "can_delegate", lambda *_: {}["no policy"])
    else:
        CLOSED.add("triage")

    with pytest.raises(Exception, match="no policy" if broken else "takes no work"):
        _dispatch(runner, queue, item, ana)

    assert (item.state, _reports(ana)) == ("failed" if broken else "refused", ["failed"])
    assert _stored_reply(runner, ana) == ["Told."]
    assert queue.runner is runner


@pytest.mark.parametrize("parked", [True, False])
def test_a_refusal_is_read_by_a_parent_its_report_resumes_with_an_answer(
    worker: TaskWorker,
    runner: JobRunner,
    queue: Any,
    triage: TeamAgent,
    ana: Any,
    monkeypatch: pytest.MonkeyPatch,
    parked: bool,
) -> None:
    """The answer is in the inbox already, as after a wake that failed. Its claim lasts the run."""
    monkeypatch.setattr(sys.modules[wake_thread.__module__], "_PAIRING_LEASE", timedelta(0))
    runner.reads, request = True, request_of(ana)
    if parked:
        waiting = (RunWaiting("question", "ask", "q1", True),)
        runs, lease = DefaultRunStore(), timedelta(minutes=1)
        async_to_sync(runs.claim)("chat", "r0", request=request, lease=lease)
        end = async_to_sync(runs.finish)
        end("chat", "r0", RunOutcome.WAITING, request=request, waiting=waiting)
        ask = async_to_sync(DefaultInboundQueue().enqueue)
        ask(CHAT, InboundKind.ANSWER, {"text": "Blue."}, request=request)
    item = _queue(ana)
    CLOSED.add("triage")

    with pytest.raises(WorkRefusedError):
        _dispatch(runner, queue, item, ana)

    assert runner.read == ([[], ["report"]] if parked else [["report"]])
    assert _reports(ana) == []


def test_a_parent_that_reads_no_mail_replies_once(
    worker: TaskWorker, runner: JobRunner, queue: Any, triage: TeamAgent, ana: Any
) -> None:
    item = _queue(ana)
    CLOSED.add("triage")

    with pytest.raises(WorkRefusedError):
        _dispatch(runner, queue, item, ana)

    assert (runner.replies, _reports(ana)) == (["chat"], ["failed"])


@pytest.mark.parametrize("runner_does", ["stores", "returns", "raises"])
def test_a_deadline_while_the_end_is_written_still_leaves_the_runner_the_last_word(
    worker: TaskWorker,
    runner: JobRunner,
    queue: Any,
    triage: TeamAgent,
    ana: Any,
    monkeypatch: pytest.MonkeyPatch,
    runner_does: str,
) -> None:
    update = QuerySet.update

    def slowly(rows: Any, **values: Any) -> int:
        if values.get("state") == "done":
            time.sleep(0.6)
        return update(rows, **values)

    async def keeps_nothing(*_: Any, capabilities: Any, **kwargs: Any) -> RunStop:
        ours = [each for each in capabilities if each.id == "work_item_ended"]
        try:
            await Agent(runner.mounts["support"][0]).run("go", timeout=0.3, capabilities=ours)
        except RunTimedOut:
            if runner_does == "raises":
                raise
        return RunStop(kwargs["thread_id"], "r", RunOutcome.TIMED_OUT)

    monkeypatch.setattr(QuerySet, "update", slowly)
    runner.limit = 0.3
    if runner_does != "stores":
        monkeypatch.setattr(runner, "run_to_first_stop", keeps_nothing)
    item = _queue(ana)

    if runner_does == "raises":
        with pytest.raises(RunTimedOut):
            _dispatch(runner, queue, item, ana)
    else:
        assert _dispatch(runner, queue, item, ana).outcome == "timed_out"

    assert (item.state, bool(item.reason)) == ("failed", True)
    assert _reports(ana) == (["timeout"] if runner_does == "stores" else [])


def test_the_reply_to_stranded_work_is_finished_and_stored(
    worker: TaskWorker, runner: JobRunner, queue: Any, triage: TeamAgent, ana: Any
) -> None:
    item = _queue(ana)
    TeamWork.objects.update(state="running", started_at=timezone.now() - timedelta(minutes=5))

    settled = settle_stranded_work(TeamWork, timeout=5.0, queue=queue)

    assert ([each.pk for each in settled], _reports(ana)) == ([item.pk], ["failed"])
    assert _stored_reply(runner, ana) == ["Told."]


def _raising(error: BaseException) -> FunctionModel:
    def answer(*_: Any) -> ModelResponse:
        raise error

    return FunctionModel(answer)


async def _too_slow(*_: Any) -> ModelResponse:
    await asyncio.sleep(5)
    raise AssertionError("the run had no deadline")


@pytest.mark.parametrize(
    ("ends", "state", "reason", "reports"),
    [
        ("parks", "waiting", "", []),
        ("cancelled", "cancelled", "", []),
        ("fails", "failed", "This work ended on an error (KeyError).", ["failed"]),
        ("times-out", "failed", "This work ran out of time.", ["timeout"]),
    ],
)
def test_a_run_that_ends_otherwise_is_recorded_before_its_job_ends_too(
    worker: TaskWorker,
    runner: JobRunner,
    queue: Any,
    triage: TeamAgent,
    ana: Any,
    ends: str,
    state: str,
    reason: str,
    reports: list[str],
) -> None:
    gated = ApprovalRequiredToolset(FunctionToolset([_delete]))
    runner.mounts["support"] = {
        "parks": (tool_calling_model("_delete", {}), (gated,)),
        "cancelled": (_raising(asyncio.CancelledError()), ()),
        "fails": (_raising(KeyError("secret")), ()),
        "times-out": (FunctionModel(_too_slow), ()),
    }[ends]
    runner.limit = 0.05 if ends == "times-out" else 5.0
    seen: list[str] = []
    sweep = _Sweep(queue)

    def late() -> None:
        sweep()
        seen.extend(TeamWork.objects.values_list("reason", flat=True))

    runner.once_stopped = late
    item = _queue(ana)

    _dispatch(runner, queue, item, ana)

    assert (sweep.states, sweep.settled, item.state) == ([state], [], state)
    assert seen[0].startswith(reason) and bool(seen[0]) == bool(reason)
    assert "secret" not in item.reason and bool(item.reason) == bool(reason)
    assert _reports(ana) == reports


def _steward_leaves(ana: Any) -> None:
    """After the worker's checks, so that the lookup on the run's own claim refuses."""
    type(ana).objects.exclude(pk=ana.pk).update(email="")


@pytest.mark.parametrize("sweeps", ["while_replying", "once_stopped"])
def test_a_refusal_on_the_runs_own_claim_is_told_and_answered_once_whatever_sweeps(
    worker: TaskWorker, runner: JobRunner, queue: Any, triage: TeamAgent, ana: Any, sweeps: str
) -> None:
    sweep = _Sweep(queue)
    runner.on_claim = lambda: _steward_leaves(ana)
    setattr(runner, sweeps, sweep)
    item = _queue(ana)

    stop = _dispatch(runner, queue, item, ana)

    assert (_reports(ana), runner.replies) == (["failed"], ["chat"])
    assert (sweep.settled, sweep.states) == ([], ["failed"])
    assert (item.state, stop.outcome) == ("failed", "error")
    assert "(PrincipalUnavailable)" in item.reason


def _failures_written(monkeypatch: pytest.MonkeyPatch, *, broken: int = 0) -> list[str]:
    """The reason of each write of a failed end; the first `broken` of them raise."""
    update, reasons = QuerySet.update, []

    def noted(rows: Any, **values: Any) -> int:
        if values.get("state") == "failed":
            reasons.append(values["reason"])
            if len(reasons) <= broken:
                raise OperationalError("no database")
        return update(rows, **values)

    monkeypatch.setattr(QuerySet, "update", noted)
    return reasons


@pytest.mark.parametrize("in_a_task", [False, True])
@pytest.mark.parametrize("then_says", [None, KeyError("the thread was not saved")])
def test_a_refusal_on_the_runs_own_claim_is_recorded_once(
    worker: TaskWorker,
    runner: JobRunner,
    queue: Any,
    triage: TeamAgent,
    ana: Any,
    monkeypatch: pytest.MonkeyPatch,
    then_says: Any,
    in_a_task: bool,
) -> None:
    run = runner.run
    if in_a_task:
        monkeypatch.setattr(runner, "run", lambda *given: asyncio.create_task(run(*given)))
    runner.on_claim, runner.then_says = lambda: _steward_leaves(ana), then_says
    item = _queue(ana)
    written = _failures_written(monkeypatch)

    with pytest.raises(KeyError) if then_says else nullcontext():
        _dispatch(runner, queue, item, ana)

    assert written == [item.reason]
    assert (item.state, _reports(ana)) == ("failed", ["failed"])
    assert "(PrincipalUnavailable)" in item.reason
    assert FIRST_RUN.get() is None


def test_a_refusal_whose_record_cannot_be_written_is_still_told(
    worker: TaskWorker,
    runner: JobRunner,
    queue: Any,
    triage: TeamAgent,
    ana: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runner.on_claim = lambda: _steward_leaves(ana)
    item = _queue(ana)
    written = _failures_written(monkeypatch, broken=1)

    _dispatch(runner, queue, item, ana)

    assert (item.state, len(written), _reports(ana)) == ("failed", 2, ["failed"])


def test_a_refusal_whose_report_fails_is_recorded_and_no_sweep_tells_it(
    worker: TaskWorker,
    runner: JobRunner,
    queue: Any,
    triage: TeamAgent,
    ana: Any,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    async def fails(*_: Any, **__: Any) -> int:
        raise OperationalError("no inbox")

    monkeypatch.setattr(queue.queue, "enqueue", fails)
    runner.on_claim = lambda: _steward_leaves(ana)
    runner.once_stopped = sweep = _Sweep(DefaultInboundQueue())
    item = _queue(ana)

    _dispatch(runner, queue, item, ana)

    assert (item.state, sweep.settled, _reports(ana)) == ("failed", [], [])
    assert "could not report its refusal" in caplog.text


@pytest.mark.parametrize("state", ["failed", "cancelled"])
def test_a_refusal_of_an_item_that_ended_already_is_not_told_as_well(
    worker: TaskWorker, runner: JobRunner, queue: Any, triage: TeamAgent, ana: Any, state: str
) -> None:
    sweep = _Sweep(DefaultInboundQueue())

    def ends_first() -> None:
        sweep() if state == "failed" else TeamWork.objects.update(state="cancelled")
        _steward_leaves(ana)

    runner.on_claim = ends_first
    item = _queue(ana)

    _dispatch(runner, queue, item, ana)

    assert (item.state, _reports(ana)) == (state, ["failed"] if state == "failed" else [])


class _GivesUp:
    """A runner that stops waiting at its timeout and leaves its run behind, to be refused."""

    def __init__(self, runner: JobRunner, ana: Any, raises: bool = False) -> None:
        self.runner, self.ana, self.raises = runner, ana, raises
        self.may_start = asyncio.Event()
        self.at_its_timeout: Callable[[], Any] = lambda: None
        self.left: asyncio.Task[Any] | None = None
        self.holding: threading.Event | None = None

    async def run_to_first_stop(self, agent_id: str, prompt: str, user: Any, **given: Any) -> Any:
        async def later() -> None:
            await self.may_start.wait()
            await sync_to_async(_steward_leaves)(self.ana)
            await StoreRunner.run_to_first_stop(self.runner, agent_id, prompt, user, **given)

        self.left = asyncio.create_task(later())
        if self.holding is None:
            await sync_to_async(self.at_its_timeout)()
        else:
            assert await asyncio.to_thread(self.holding.wait, 5.0)
        if self.raises:
            raise TimeoutError
        return RunStop(given["thread_id"], "r1", RunOutcome.TIMED_OUT)

    async def job(self, queue: Any, item: Any, ends: Any = None) -> Any:
        """Run the job, then the run it left behind. What that run raised."""
        service: Any = kernel_spec(run_work_item(TeamWork, self, timeout=5.0, queue=queue)).service
        with pytest.raises(ends) if ends else nullcontext():
            await service(user=self.ana, data=WorkDispatch(work_item_id=item.pk))
        self.may_start.set()
        [refused] = await asyncio.gather(self.left, return_exceptions=True)
        return refused

    def works(self, queue: Any, item: Any, ends: Any = None) -> Any:
        refused = async_to_sync(self.job)(queue, item, ends)
        item.refresh_from_db()
        return refused


def _slow_end(monkeypatch: pytest.MonkeyPatch, begun: Any, fails: bool = False) -> None:
    """Hold the first write of `failed` once it is in the database, or once it failed there."""
    aupdate, slowed = QuerySet.aupdate, []

    async def slowly(rows: Any, **values: Any) -> int:
        if values.get("state") != "failed" or slowed:
            return await aupdate(rows, **values)
        slowed.append(True)
        written = 0 if fails else await aupdate(rows, **values)
        begun()
        await asyncio.sleep(0.2)
        if fails:
            raise OperationalError("no database")
        return written

    monkeypatch.setattr(QuerySet, "aupdate", slowly)


@pytest.mark.parametrize("raises", [False, True])
@pytest.mark.parametrize(
    ("meanwhile", "state", "told"),
    [("nothing", "failed", 1), ("sweep", "failed", 1), ("cancelled", "cancelled", 0)],
)
def test_a_run_left_behind_is_told_of_only_if_no_one_else_ended_its_item(
    worker: TaskWorker,
    runner: JobRunner,
    queue: Any,
    triage: TeamAgent,
    ana: Any,
    raises: bool,
    meanwhile: str,
    state: str,
    told: int,
) -> None:
    gives_up = _GivesUp(runner, ana, raises)
    if meanwhile == "sweep":
        gives_up.at_its_timeout = _Sweep(DefaultInboundQueue())
    elif meanwhile == "cancelled":
        gives_up.at_its_timeout = lambda: TeamWork.objects.update(state="cancelled")
    item = _queue(ana)

    refused = gives_up.works(queue, item, TimeoutError if raises else None)

    assert isinstance(refused, PrincipalUnavailable)
    assert (item.state, _reports(ana)) == (state, ["failed"] * told)


@pytest.mark.parametrize("raises", [False, True])
@pytest.mark.parametrize("fails", [False, True])
def test_a_run_left_behind_and_refused_while_its_item_s_end_is_written_is_told(
    worker: TaskWorker,
    runner: JobRunner,
    queue: Any,
    triage: TeamAgent,
    ana: Any,
    monkeypatch: pytest.MonkeyPatch,
    raises: bool,
    fails: bool,
) -> None:
    gives_up = _GivesUp(runner, ana, raises)
    _slow_end(monkeypatch, gives_up.may_start.set, fails)
    item = _queue(ana)
    ends = TimeoutError if raises else OperationalError if fails else None

    refused = gives_up.works(queue, item, ends)

    assert isinstance(refused, PrincipalUnavailable)
    assert (item.state, _reports(ana)) == ("failed", ["failed"])
    assert ("(PrincipalUnavailable)" in item.reason) == fails


@pytest.mark.parametrize("raises", [False, True])
def test_a_refusal_still_being_recorded_when_the_runner_gives_up_keeps_its_reason(
    worker: TaskWorker,
    runner: JobRunner,
    queue: Any,
    triage: TeamAgent,
    ana: Any,
    monkeypatch: pytest.MonkeyPatch,
    raises: bool,
) -> None:
    gives_up, refusing = _GivesUp(runner, ana, raises), threading.Event()
    _slow_end(monkeypatch, refusing.set)
    given = gives_up.run_to_first_stop

    async def waits(*args: Any, **kwargs: Any) -> Any:
        gives_up.may_start.set()
        stop = asyncio.ensure_future(given(*args, **kwargs))
        with suppress(TimeoutError):
            await asyncio.wait_for(asyncio.shield(stop), 0)
        assert await asyncio.to_thread(refusing.wait, 5.0)
        return await stop

    monkeypatch.setattr(gives_up, "run_to_first_stop", waits)
    item = _queue(ana)

    gives_up.works(queue, item, TimeoutError if raises else None)

    assert (item.state, _reports(ana)) == ("failed", ["failed"])
    assert "(PrincipalUnavailable)" in item.reason


def test_a_job_cancelled_while_a_refusal_is_recorded_leaves_the_refusal_its_report(
    worker: TaskWorker,
    runner: JobRunner,
    queue: Any,
    triage: TeamAgent,
    ana: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gives_up, refusing = _GivesUp(runner, ana), threading.Event()
    _slow_end(monkeypatch, refusing.set)
    given = gives_up.run_to_first_stop

    async def waits(*args: Any, **kwargs: Any) -> Any:
        gives_up.may_start.set()
        stop = await given(*args, **kwargs)
        assert await asyncio.to_thread(refusing.wait, 5.0)
        asyncio.get_running_loop().call_later(0.05, jobs[0].cancel)
        return stop

    monkeypatch.setattr(gives_up, "run_to_first_stop", waits)
    item, jobs = _queue(ana), []
    service: Any = kernel_spec(run_work_item(TeamWork, gives_up, timeout=5.0, queue=queue)).service

    async def cancelled() -> Any:
        jobs.append(asyncio.create_task(service(user=ana, data=WorkDispatch(work_item_id=item.pk))))
        with pytest.raises(asyncio.CancelledError):
            await jobs[0]
        [refused] = await asyncio.gather(gives_up.left, return_exceptions=True)
        return refused

    refused = async_to_sync(cancelled)()

    item.refresh_from_db()
    assert isinstance(refused, PrincipalUnavailable)
    assert (item.state, _reports(ana)) == ("failed", ["failed"])


@pytest.mark.parametrize("raises", [False, True])
def test_a_run_left_behind_that_holds_the_thread_its_item_s_end_needs_is_still_refused(
    worker: TaskWorker,
    runner: JobRunner,
    queue: Any,
    triage: TeamAgent,
    ana: Any,
    monkeypatch: pytest.MonkeyPatch,
    raises: bool,
) -> None:
    monkeypatch.setattr(sys.modules[run_work_item.__module__], "_LAST_WRITE_SECONDS", 0.2)
    gives_up, ending, ends = _GivesUp(runner, ana, raises), threading.Event(), _ItemRun.ends
    gives_up.holding = threading.Event()

    async def begins(ended: Any, write: Any) -> Any:
        ending.set()
        return await ends(ended, write)

    monkeypatch.setattr(_ItemRun, "ends", begins)
    given = StoreRunner.run_to_first_stop

    async def holds(*args: Any, **kwargs: Any) -> Any:
        def on_the_thread() -> Any:
            gives_up.holding.set()
            assert ending.wait(5.0)
            return async_to_sync(given)(*args, **kwargs)

        return await sync_to_async(on_the_thread)()

    monkeypatch.setattr(StoreRunner, "run_to_first_stop", holds)
    gives_up.may_start.set()
    item = _queue(ana)

    async def bounded() -> Any:
        return await asyncio.wait_for(gives_up.job(queue, item, ends_with), 10.0)

    ends_with = TimeoutError if raises else None
    refused = async_to_sync(bounded)()

    item.refresh_from_db()
    assert isinstance(refused, PrincipalUnavailable)
    assert (item.state, _reports(ana)) == ("failed", ["failed"])


@pytest.mark.parametrize("first", ["done", "failed"])
def test_a_later_run_that_is_refused_is_told_and_leaves_the_items_end(
    worker: TaskWorker,
    runner: JobRunner,
    queue: Any,
    triage: TeamAgent,
    ana: Any,
    monkeypatch: pytest.MonkeyPatch,
    first: str,
) -> None:
    states: list[str] = []
    item = _queue(ana)

    def again() -> None:
        _steward_leaves(ana)
        with pytest.raises(PrincipalUnavailable):
            async_to_sync(runner.run)("support", item.thread_id, ana)
        states.extend(TeamWork.objects.values_list("state", flat=True))

    runner.while_replying = again
    if first == "failed":
        runner.on_claim = lambda: _steward_leaves(ana)
    written = _failures_written(monkeypatch)

    _dispatch(runner, queue, item, ana)

    assert (states, item.state, len(written)) == ([first], first, int(first == "failed"))
    assert _reports(ana) == ["ok" if first == "done" else "failed", "failed"]


@pytest.mark.parametrize("fails", [False, True])
def test_a_run_begun_after_a_refusal_in_the_same_call_has_its_own_end(
    worker: TaskWorker,
    runner: JobRunner,
    queue: Any,
    triage: TeamAgent,
    ana: Any,
    steward: Any,
    fails: bool,
) -> None:
    def once() -> None:
        if runner.seen:
            type(steward).objects.filter(pk=steward.pk).update(email=steward.email)
        else:
            _steward_leaves(ana)

    runner.runs_twice, runner.on_claim = True, once
    runner.then_says = KeyError("the thread was not saved") if fails else None
    item = _queue(ana)

    with pytest.raises(KeyError) if fails else nullcontext():
        _dispatch(runner, queue, item, ana)

    assert (item.state, "(KeyError)" in item.reason) == ("failed" if fails else "done", fails)
    assert _reports(ana) == ["failed", "ok"]


@pytest.mark.parametrize("changed", [False, True])
def test_a_refused_item_that_is_cancelled_later_says_so(
    worker: TaskWorker, runner: JobRunner, queue: Any, triage: TeamAgent, ana: Any, changed: bool
) -> None:
    """By a change of its row, or by what the runner says at last."""
    runner.on_claim = lambda: _steward_leaves(ana)
    if changed:
        runner.once_stopped = lambda: TeamWork.objects.update(state="cancelled")
    else:
        runner.then_says = RunStop("c", "r", RunOutcome.CANCELLED)
    item = _queue(ana)

    stop = _dispatch(runner, queue, item, ana)

    assert (item.state, stop.outcome) == ("cancelled", "cancelled")


def _delete() -> str:
    raise AssertionError("no one approved this")


def test_what_the_runner_says_at_last_replaces_what_the_run_recorded(
    worker: TaskWorker, runner: JobRunner, queue: Any, triage: TeamAgent, ana: Any
) -> None:
    states: list[str] = []
    runner.once_stopped = lambda: states.extend(TeamWork.objects.values_list("state", flat=True))
    runner.then_says = KeyError("the thread was not saved")
    item = _queue(ana)

    with pytest.raises(KeyError):
        _dispatch(runner, queue, item, ana)

    assert (states, item.state) == (["done"], "failed")
    assert "(KeyError)" in item.reason


def test_an_item_changed_after_its_run_stopped_keeps_that_state(
    worker: TaskWorker, runner: JobRunner, queue: Any, triage: TeamAgent, ana: Any
) -> None:
    runner.once_stopped = lambda: TeamWork.objects.update(state="cancelled")
    item = _queue(ana)

    stop = _dispatch(runner, queue, item, ana)

    assert (item.state, stop.outcome) == ("cancelled", "cancelled")


@pytest.mark.parametrize("cancelled", [False, True])
def test_a_runner_that_runs_the_item_twice_in_one_call_runs_it_unless_cancelled(
    worker: TaskWorker,
    runner: JobRunner,
    queue: Any,
    triage: TeamAgent,
    ana: Any,
    cancelled: bool,
) -> None:
    def between() -> None:
        if cancelled and runner.seen:
            TeamWork.objects.update(cancel_requested_at=timezone.now())

    runner.runs_twice, runner.on_claim = True, between
    item = _queue(ana)

    _dispatch(runner, queue, item, ana)

    assert item.state == ("cancelled" if cancelled else "done")
    assert _reports(ana) == (["ok"] if cancelled else ["ok", "ok"])


def test_a_queued_runner_hands_the_reply_to_a_worker(
    worker: TaskWorker, runner: JobRunner, queue: Any, triage: TeamAgent, ana: Any
) -> None:
    runner.queued = True
    item = _queue(ana)
    CLOSED.add("triage")

    with pytest.raises(Exception, match="takes no work"):
        _dispatch(runner, queue, item, ana)

    assert [start["thread_id"] for start in runner.started] == ["chat"]
    assert runner.replies == []
    assert queue.runner is runner


def test_a_wake_that_waits_still_marks_its_prompt(
    worker: TaskWorker, runner: JobRunner, queue: Any, triage: TeamAgent, ana: Any
) -> None:
    given: list[Any] = []

    async def told(*args: Any, **kwargs: Any) -> RunStop:
        given.append(kwargs.get("prompt_metadata"))
        return RunStop("chat", "r", RunOutcome.COMPLETED)

    runner.accepts_prompt_metadata, runner.run_to_first_stop = True, told
    item = _queue(ana)
    CLOSED.add("triage")

    with pytest.raises(Exception, match="takes no work"):
        _dispatch(runner, queue, item, ana)

    assert given == [{"origin": "wake"}]


async def test_a_refusal_told_from_a_loop_that_stays_waits_for_no_reply(
    runner: JobRunner, queue: Any, ana: Any
) -> None:
    left: list[asyncio.Task[Any]] = []
    token = JOB.set(left)
    await report_refusal(queue, CHAT, ThreadRef("c1", "support"), ana, "No longer allowed.")
    JOB.reset(token)

    assert [start["thread_id"] for start in runner.started] == ["chat"]
    assert runner.replies == []

    # A write still in its thread when the test ends commits after the flush.
    await asyncio.gather(*left)
    assert runner.replies == ["chat"]
