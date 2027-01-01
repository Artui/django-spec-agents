from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from contextlib import nullcontext
from contextvars import Context, copy_context
from datetime import timedelta
from typing import Any

import pytest
from asgiref.sync import async_to_sync, sync_to_async
from django.core.exceptions import ImproperlyConfigured
from django.db import OperationalError
from django.db.models import F
from django.db.models.query import QuerySet
from django.utils import timezone
from django_service_specs import (
    ActingFor,
    NotPermitted,
    PermissionCheck,
    PrincipalUnavailable,
    ServiceSpec,
    kernel_spec,
)
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart
from pydantic_ai.models.function import FunctionModel
from pydantic_ai.toolsets import ApprovalRequiredToolset, FunctionToolset
from pydantic_ai_harness.memory import Memory

from django_spec_agents import AgentDeps, memory_namespace_for_run
from django_spec_agents.child_sessions.first_run import FIRST_RUN
from django_spec_agents.contrib.store.default_inbound_queue import DefaultInboundQueue
from django_spec_agents.contrib.store.default_memory_store import DefaultMemoryStore
from django_spec_agents.contrib.store.models import StoredMemory
from django_spec_agents.headless.types.headless_runner import HeadlessRunner
from django_spec_agents.headless.types.run_stop import RunStop
from django_spec_agents.persistence.types.run_outcome import RunOutcome
from django_spec_agents.persistence.types.thread_ref import ThreadRef
from django_spec_agents.spec_tools import SpecToolset
from django_spec_agents.testing import tool_calling_model
from django_spec_agents.work_items import run_work_item as run_work_item_module
from django_spec_agents.work_items.enqueue_work import enqueue_work
from django_spec_agents.work_items.run_work_item import run_work_item
from django_spec_agents.work_items.settle_stranded_work import settle_stranded_work
from django_spec_agents.work_items.types.work_dispatch import WorkDispatch
from django_spec_agents.work_items.work_refused_error import WorkRefusedError
from tests.headless.task_worker import TaskWorker
from tests.named_agents.testapp.models import (
    CLOSED,
    Bot,
    TeamAgent,
    TeamPolicy,
    TeamWork,
)
from tests.work_items.conftest import SAYS_DONE
from tests.work_items.runner import StoreRunner, own_tool, request_of

pytestmark = pytest.mark.django_db(transaction=True)

CHAT = ThreadRef("chat", "main")
NOTES = {"file": "MEMORY.md", "content": "Prefers tables."}


class _MayRefund(PermissionCheck):
    message = "No refunds."

    def has_permission(self, principal: Any, spec: Any) -> bool:
        return getattr(principal, "may_refund", None) or getattr(principal, "username", "") == "ana"


def _refunds(ran: list[Any]) -> SpecToolset:
    def refund(user: Any) -> dict[str, bool]:
        """Refund an order."""
        ran.append(user)
        return {"refunded": True}

    spec = ServiceSpec(service=refund, permissions=[_MayRefund()], atomic=False)
    return SpecToolset({"refund": spec}, descriptions={"refund": "Refund an order."})


def _queue(ana: Any, *behind: tuple[str, Any], agent: str = "triage") -> TeamWork:
    return enqueue_work(TeamWork, agent, "Go.", [*behind, ("user", ana.pk)], parent=CHAT)


def _run(worker: TaskWorker, item: TeamWork) -> TeamWork:
    assert item.queue_run_id is not None
    worker.run(item.queue_run_id)
    item.refresh_from_db()
    return item


def _reports(user: Any) -> list[tuple[str, str]]:
    pending = async_to_sync(DefaultInboundQueue().pending)(CHAT, request=request_of(user))
    return [(message.body["outcome"], message.body["output"]) for message in pending]


def test_the_runner_double_has_the_shape_it_stands_in_for(runner: StoreRunner) -> None:
    spec = kernel_spec(run_work_item(TeamWork, runner, timeout=5.0))

    assert isinstance(runner, HeadlessRunner)
    assert (spec.atomic, spec.idempotent) == (False, False)


def test_an_item_runs_as_its_chain_into_its_thread_and_reports_to_the_parent(
    worker: TaskWorker, runner: StoreRunner, triage: TeamAgent, bot: Bot, ana: Any
) -> None:
    item = _run(worker, _queue(ana))

    assert (item.state, item.reason) == ("done", "")
    [deps] = runner.seen
    assert (deps.user, deps.principal) == (ana, ActingFor((bot, ana)))
    assert deps.chain == (("agent", "triage"), ("user", str(ana.pk)))
    assert worker.rows[item.queue_run_id].output["thread_id"] == item.thread_id
    assert _reports(ana) == [("ok", "done")]


def test_an_item_with_no_parent_still_runs_as_its_chain_and_reports_to_no_one(
    worker: TaskWorker, runner: StoreRunner, triage: TeamAgent, bot: Bot, ana: Any
) -> None:
    item = _run(worker, enqueue_work(TeamWork, "triage", "Go.", [("user", ana.pk)]))
    async_to_sync(runner.run)("support", item.thread_id, ana)

    assert item.state == "done"
    assert [deps.principal for deps in runner.seen] == [ActingFor((bot, ana))] * 2
    assert _reports(ana) == []


def test_work_sees_its_own_mounts_tools(
    worker: TaskWorker, runner: StoreRunner, triage: TeamAgent, ana: Any
) -> None:
    runner.mounts["support"] = (tool_calling_model("own_tool"), ())

    assert _run(worker, _queue(ana)).state == "done"


@pytest.mark.parametrize(
    ("triage_may", "research_may", "ran"),
    [(True, True, 1), (False, True, 0), (True, False, 0)],
    ids=["every-link", "not-the-delegating-agent", "not-the-agent"],
)
def test_a_spec_runs_in_delegated_work_only_where_every_link_may_run_it(
    worker: TaskWorker,
    runner: StoreRunner,
    triage: TeamAgent,
    research: TeamAgent,
    ana: Any,
    triage_may: bool,
    research_may: bool,
    ran: int,
) -> None:
    Bot.objects.filter(key="triage-bot").update(may_refund=triage_may)
    Bot.objects.filter(key="research-bot").update(may_refund=research_may)
    refunded: list[Any] = []
    runner.mounts["research"] = (tool_calling_model("refund"), [_refunds(refunded)])

    item = _run(worker, _queue(ana, ("agent", "triage"), agent="research"))

    assert len(refunded) == ran
    assert (item.state == "done") is bool(ran)


def test_a_person_without_the_right_gains_nothing_from_the_agent(
    worker: TaskWorker, runner: StoreRunner, triage: TeamAgent, steward: Any
) -> None:
    Bot.objects.update(may_refund=True)
    refunded: list[Any] = []
    runner.mounts["support"] = (tool_calling_model("refund"), [_refunds(refunded)])

    assert _run(worker, _queue(steward)).state == "failed"
    assert refunded == []


def test_the_worker_refuses_a_row_whose_chain_has_no_person(
    worker: TaskWorker, runner: StoreRunner, triage: TeamAgent, research: TeamAgent, ana: Any
) -> None:
    item = _queue(ana)
    TeamWork.objects.update(chain=[["agent", "triage"], ["agent", "research"]])

    _run(worker, item)

    assert (item.state, runner.seen) == ("refused", [])
    assert item.reason == "This work names no person it is for."


@pytest.mark.parametrize("lost", ["deactivated", "invalid", "agent-disabled", "person"])
def test_a_queued_item_whose_link_lost_access_fails_at_its_dispatch(
    worker: TaskWorker,
    runner: StoreRunner,
    triage: TeamAgent,
    research: TeamAgent,
    ana: Any,
    steward: Any,
    lost: str,
) -> None:
    item = _queue(ana, ("agent", "triage"), agent="research")
    if lost == "deactivated":
        type(steward).objects.filter(pk=steward.pk).update(is_active=False)
    elif lost == "invalid":
        type(steward).objects.filter(pk=steward.pk).update(email="")
    elif lost == "agent-disabled":
        TeamAgent.objects.filter(handle="triage").update(enabled=False)
    else:
        type(ana).objects.filter(pk=ana.pk).update(is_active=False)

    _run(worker, item)

    assert runner.seen == []
    if lost == "person":
        assert worker.rows[item.queue_run_id].state == "AUTHORIZATION_LAPSED"
        assert _reports(ana) == []
    else:
        assert item.state == "refused"
        assert _reports(ana) == [("failed", item.reason)]


def test_the_worker_asks_the_policy_and_the_configuration_again(
    worker: TaskWorker, runner: StoreRunner, triage: TeamAgent, ana: Any
) -> None:
    closed, repointed = _queue(ana), _queue(ana)
    CLOSED.add("triage")
    _run(worker, closed)
    CLOSED.clear()
    TeamAgent.objects.update(agent_id="research")
    _run(worker, repointed)

    assert (closed.state, repointed.state, runner.seen) == ("refused", "refused", [])
    assert "takes no work" in closed.reason
    assert "does not run 'support'" in repointed.reason


def test_a_refusal_with_no_parent_or_no_queue_is_only_recorded(
    worker: TaskWorker,
    runner: StoreRunner,
    triage: TeamAgent,
    ana: Any,
    caplog: pytest.LogCaptureFixture,
) -> None:
    alone = enqueue_work(TeamWork, "triage", "Go.", [("user", ana.pk)])
    silent = _queue(ana)
    CLOSED.add("triage")
    _run(worker, alone)
    worker.specs = {"work": run_work_item(TeamWork, runner, timeout=5.0)}
    _run(worker, silent)

    assert (alone.state, silent.state, _reports(ana)) == ("refused", "refused", [])
    assert "could not report" not in caplog.text


def test_a_refusal_that_cannot_be_reported_is_logged_and_still_recorded(
    worker: TaskWorker,
    runner: StoreRunner,
    triage: TeamAgent,
    ana: Any,
    caplog: pytest.LogCaptureFixture,
) -> None:
    broken: Any = object()
    item = _queue(ana)
    CLOSED.add("triage")
    worker.specs = {"work": run_work_item(TeamWork, runner, timeout=5.0, queue=broken)}

    assert _run(worker, item).state == "refused"
    assert "could not report its refusal" in caplog.text


def test_an_item_for_someone_else_or_that_is_gone_may_not_be_run(
    worker: TaskWorker, triage: TeamAgent, ana: Any, steward: Any
) -> None:
    item = _queue(ana)

    for actor, pk in ((steward, item.pk), (ana, item.pk + 1)):
        with pytest.raises(NotPermitted):
            worker.enqueue("work", {"work_item_id": str(pk)}, actor=actor)


def test_an_item_asked_about_without_arguments_is_refused(
    worker: TaskWorker, runner: StoreRunner, ana: Any
) -> None:
    [check] = kernel_spec(worker.specs["work"]).permissions

    assert check.has_permission(ana, None) is False


def test_an_item_no_longer_queued_runs_nothing(
    worker: TaskWorker, runner: StoreRunner, triage: TeamAgent, ana: Any
) -> None:
    item = _queue(ana)
    TeamWork.objects.update(state="cancelled")

    _run(worker, item)

    assert (item.state, runner.seen) == ("cancelled", [])
    assert worker.rows[item.queue_run_id].output["outcome"] == "cancelled"


def test_a_run_that_raises_leaves_the_item_failed(
    worker: TaskWorker, runner: StoreRunner, triage: TeamAgent, ana: Any
) -> None:
    def broken(*_: Any) -> ModelResponse:
        raise RuntimeError("no model")

    runner.mounts["support"] = (FunctionModel(broken), ())

    item = _run(worker, _queue(ana))

    assert (item.state, worker.rows[str(item.queue_run_id)].state) == ("failed", "FAILED")
    assert (
        item.reason == "This work ended on an error (RuntimeError). Part of it may have been done."
    )
    assert _reports(ana) == [("failed", "no model")]


def test_a_run_that_was_begun_and_returns_failed_is_told_by_the_run_alone(
    worker: TaskWorker, runner: StoreRunner, triage: TeamAgent, ana: Any
) -> None:
    def broken(*_: Any) -> ModelResponse:
        raise RuntimeError("no model")

    runner.quiet = True
    runner.mounts["support"] = (FunctionModel(broken), ())

    item = _run(worker, _queue(ana))

    assert item.reason == "This work's run failed. Part of it may have been done."
    assert _reports(ana) == [("failed", "no model")]


def _park(worker: TaskWorker, runner: StoreRunner, ana: Any) -> TeamWork:
    gated = ApprovalRequiredToolset(FunctionToolset([_delete]))
    runner.mounts["support"] = (
        FunctionModel(lambda *_: ModelResponse([ToolCallPart("_delete", {})])),
        [gated],
    )
    return _run(worker, _queue(ana))


def _delete() -> str:
    return "deleted"


def test_an_item_that_needs_an_approval_parks_and_reports_nothing_yet(
    worker: TaskWorker, runner: StoreRunner, triage: TeamAgent, ana: Any
) -> None:
    assert _park(worker, runner, ana).state == "waiting"
    assert _reports(ana) == []


def test_a_parked_thread_whose_steward_left_does_not_run_again(
    worker: TaskWorker, runner: StoreRunner, triage: TeamAgent, ana: Any, steward: Any
) -> None:
    item = _park(worker, runner, ana)
    type(steward).objects.filter(pk=steward.pk).update(email="")

    with pytest.raises(PrincipalUnavailable, match="no steward who may answer"):
        async_to_sync(runner.run)("support", item.thread_id, ana)

    [(outcome, reason)] = _reports(ana)
    assert outcome == "failed"
    assert "no steward who may answer" in reason


def test_a_later_run_whose_lookup_breaks_reports_no_error_text(
    worker: TaskWorker,
    runner: StoreRunner,
    triage: TeamAgent,
    ana: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def breaks(*_: Any) -> bool:
        raise RuntimeError("secret dsn")

    item = _park(worker, runner, ana)
    monkeypatch.setattr(TeamPolicy, "steward_valid", breaks)

    with pytest.raises(RuntimeError, match="secret dsn"):
        async_to_sync(runner.run)("support", item.thread_id, ana)

    [(outcome, reason)] = _reports(ana)
    assert outcome == "failed" and reason and "secret dsn" not in reason


def test_an_unlinked_parked_thread_still_runs_as_its_chain(
    worker: TaskWorker, runner: StoreRunner, triage: TeamAgent, bot: Bot, ana: Any
) -> None:
    item = _park(worker, runner, ana)
    store = runner.store("support")
    async_to_sync(store.unlink_parent)(item.thread_id, request=request_of(ana))
    async_to_sync(runner.run)("support", item.thread_id, ana)

    unlinked = async_to_sync(store.load)(item.thread_id, request=request_of(ana))
    assert unlinked is not None and unlinked.parent is None
    assert runner.seen[-1].principal == ActingFor((bot, ana))
    assert own_tool() == "mine"


def _remembering() -> Memory[AgentDeps]:
    return Memory(DefaultMemoryStore(), namespace=lambda ctx: memory_namespace_for_run(ctx.deps))


def _remembered() -> set[str]:
    return {path.split("/")[0] for path in StoredMemory.objects.values_list("path", flat=True)}


def test_every_run_of_a_chained_thread_writes_the_agents_memory_and_never_the_persons(
    worker: TaskWorker,
    runner: StoreRunner,
    triage: TeamAgent,
    ana: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def slowly(*_: Any) -> bool:
        time.sleep(0.05)
        return True

    monkeypatch.setattr(TeamPolicy, "steward_valid", slowly)
    runner.mounted = [_remembering()]
    runner.mounts["support"] = (tool_calling_model("write_memory", NOTES), ())

    item = _run(worker, _queue(ana))
    first = _remembered()
    StoredMemory.objects.all().delete()
    async_to_sync(runner.run)("support", item.thread_id, ana)

    assert item.state == "done"
    assert (first, _remembered()) == ({"agent-triage"}, {"agent-triage"})


@pytest.mark.parametrize("broken", ["chain", "kind", "lineage", "policy"])
def test_a_check_that_breaks_ends_the_item_and_tells_the_parent(
    worker: TaskWorker,
    runner: StoreRunner,
    triage: TeamAgent,
    ana: Any,
    monkeypatch: pytest.MonkeyPatch,
    broken: str,
) -> None:
    def breaks(*_: Any) -> bool:
        raise RuntimeError("no policy today")

    item, person = _queue(ana), ["user", str(ana.pk)]
    if broken == "policy":
        monkeypatch.setattr(TeamPolicy, "can_delegate", breaks)
    elif broken == "lineage":
        TeamWork.objects.update(lineage={})
    else:
        first = ["agent"] if broken == "chain" else ["robot", "r2"]
        TeamWork.objects.update(chain=[first, person])

    _run(worker, item)

    assert (item.state, runner.seen) == ("refused" if broken == "kind" else "failed", [])
    assert item.reason and "no policy today" not in item.reason
    assert _reports(ana) == [("failed", item.reason)]


def test_a_runner_that_reads_nothing_of_the_lineage_is_refused_on_the_first_run(
    worker: TaskWorker, runner: StoreRunner, triage: TeamAgent, ana: Any
) -> None:
    runner.acts = runner.composes = False
    runner.mounted = [_remembering()]
    runner.mounts["support"] = (tool_calling_model("write_memory", NOTES), ())

    assert _run(worker, _queue(ana)).state == "failed"
    assert _remembered() == set()


def test_a_runner_that_forgets_to_act_as_the_chain_is_refused_before_any_step(
    worker: TaskWorker, runner: StoreRunner, triage: TeamAgent, ana: Any
) -> None:
    asked: list[Any] = []
    runner.acts, runner.mounted = False, [_remembering()]
    runner.mounts["support"] = (FunctionModel(lambda *_: asked.append(_) or 1 / 0), ())

    item = _run(worker, _queue(ana))
    with pytest.raises(ImproperlyConfigured, match="act_as_stored_chain"):
        async_to_sync(runner.run)("support", item.thread_id, ana)

    assert item.state == "failed"
    assert (asked, _remembered()) == ([], set())


def _lose_worker(item: TeamWork, *, seconds: float = 100.0, state: str = "running") -> TeamWork:
    """The row a killed worker leaves behind; the spec's timeout here is 30 seconds."""
    started = timezone.now() - timedelta(seconds=seconds)
    TeamWork.objects.filter(pk=item.pk).update(state=state, started_at=started)
    return item


def _settle(queue: Any = None) -> list[Any]:
    settled = settle_stranded_work(TeamWork, timeout=30.0, queue=queue or DefaultInboundQueue())
    return [item.pk for item in settled]


def _settle_as_if_late(*_: Any) -> None:
    TeamWork.objects.update(started_at=F("started_at") - timedelta(hours=1))
    assert len(_settle()) == 1


def _deliver_again(worker: TaskWorker, item: TeamWork) -> Any:
    row = worker.rows[str(item.queue_run_id)]
    row.state, row.output = "PENDING", None
    _run(worker, item)
    return row


def test_an_item_whose_worker_died_is_failed_and_its_parent_told_once(
    worker: TaskWorker, runner: StoreRunner, triage: TeamAgent, ana: Any
) -> None:
    item = _lose_worker(_queue(ana))

    assert (_settle(), _settle()) == ([item.pk], [])

    item.refresh_from_db()
    assert (item.state, runner.seen) == ("failed", [])
    assert "stopped before it said how it ended" in item.reason
    assert _reports(ana) == [("failed", item.reason)]
    assert TeamAgent.objects.get().charter_failures == 0


@pytest.mark.parametrize(
    ("state", "seconds"),
    [("running", 80.0), ("queued", 100.0), ("waiting", 100.0), ("done", 100.0), ("cancelled", 100)],
    ids=["within-its-limit", "queued", "waiting", "done", "cancelled"],
)
def test_an_item_that_may_be_alive_or_does_not_run_is_not_settled(
    worker: TaskWorker, triage: TeamAgent, ana: Any, state: str, seconds: float
) -> None:
    item = _lose_worker(_queue(ana), seconds=seconds, state=state)

    assert _settle() == []

    item.refresh_from_db()
    assert (item.state, item.reason, _reports(ana)) == (state, "", [])


def test_an_item_that_ran_before_there_was_a_start_time_is_not_settled(
    worker: TaskWorker, triage: TeamAgent, ana: Any
) -> None:
    _queue(ana)
    TeamWork.objects.update(state="running")

    assert _settle() == []


def test_two_sweeps_that_both_read_an_item_tell_its_parent_once(
    worker: TaskWorker, triage: TeamAgent, ana: Any
) -> None:
    class Overtaken(DefaultInboundQueue):
        async def enqueue(self, *args: Any, **kwargs: Any) -> int:
            others.extend(await sync_to_async(_settle)())
            return await super().enqueue(*args, **kwargs)

    others: list[Any] = []
    first, second = _lose_worker(_queue(ana)), _lose_worker(_queue(ana))

    assert (_settle(Overtaken()), others) == ([first.pk], [second.pk])
    assert len(_reports(ana)) == 2


def test_an_item_of_a_person_who_may_not_act_is_settled_and_wakes_nothing_of_theirs(
    worker: TaskWorker, triage: TeamAgent, ana: Any, caplog: pytest.LogCaptureFixture
) -> None:
    item = _lose_worker(_queue(ana))
    type(ana).objects.filter(pk=ana.pk).update(is_active=False)

    assert _settle() == [item.pk]
    assert _reports(ana) == []
    assert "no one was told" in caplog.text


def test_a_duty_whose_worker_died_is_reported_to_its_stewards_thread(
    worker: TaskWorker, triage: TeamAgent, steward: Any
) -> None:
    TeamAgent.objects.update(charter_tools=["refund"])
    item = _lose_worker(enqueue_work(TeamWork, "triage", "Go.", [], parent=CHAT))

    assert _settle() == [item.pk]
    assert [outcome for outcome, _ in _reports(steward)] == ["failed"]
    assert TeamAgent.objects.get().charter_failures == 1


@pytest.mark.parametrize(
    ("state", "outcome"),
    [
        ("done", "completed"),
        ("failed", "error"),
        ("refused", "error"),
        ("cancelled", "cancelled"),
    ],
)
def test_an_item_delivered_again_presents_how_it_ended(
    worker: TaskWorker,
    runner: StoreRunner,
    triage: TeamAgent,
    ana: Any,
    state: str,
    outcome: str,
) -> None:
    item = _lose_worker(_queue(ana), state=state)

    row = _deliver_again(worker, item)

    assert (row.output["outcome"], row.output["thread_id"]) == (outcome, item.thread_id)
    assert (item.state, runner.seen, _reports(ana)) == (state, [], [])


@pytest.mark.parametrize("state", ["running", "waiting"])
def test_an_item_delivered_again_with_no_end_yet_says_so_and_is_left_alone(
    worker: TaskWorker, runner: StoreRunner, triage: TeamAgent, ana: Any, state: str
) -> None:
    item = _lose_worker(_queue(ana), seconds=80.0, state=state)
    service: Any = kernel_spec(worker.specs["work"]).service

    row = _deliver_again(worker, item)
    with pytest.raises(WorkRefusedError, match=f"started before, and is {state}") as refusal:
        async_to_sync(service)(ana, WorkDispatch(str(item.pk)))

    assert (refusal.value.refused, row.state, row.output) == ("started", "FAILED", None)
    assert (item.state, runner.seen, _reports(ana)) == (state, [], [])


def test_an_item_delivered_again_past_its_limit_is_settled_and_presents_that(
    worker: TaskWorker, runner: StoreRunner, triage: TeamAgent, ana: Any
) -> None:
    item, other = _lose_worker(_queue(ana)), _lose_worker(_queue(ana))

    row = _deliver_again(worker, item)

    other.refresh_from_db()
    assert row.output["outcome"] == "error"
    assert (item.state, other.state, runner.seen) == ("failed", "running", [])
    assert _reports(ana) == [("failed", item.reason)]


def _model(during: Callable[[], Any]) -> FunctionModel:
    async def answer(*_: Any) -> ModelResponse:
        await sync_to_async(during)()
        return ModelResponse([TextPart("done")])

    return FunctionModel(answer)


def test_a_run_that_outlives_its_settling_changes_nothing_and_still_reports(
    worker: TaskWorker, runner: StoreRunner, triage: TeamAgent, ana: Any
) -> None:
    runner.mounts["support"] = (_model(_settle_as_if_late), ())

    item = _run(worker, _queue(ana))

    assert item.state == "failed"
    assert worker.rows[str(item.queue_run_id)].output["outcome"] == "error"
    assert _reports(ana) == [("failed", item.reason), ("ok", "done")]


def test_a_run_whose_item_was_settled_before_its_first_step_does_not_begin(
    worker: TaskWorker, runner: StoreRunner, triage: TeamAgent, ana: Any
) -> None:
    asked: list[str] = []
    runner.mounts["support"] = (_model(lambda: asked.append("model")), ())
    runner.on_claim = _settle_as_if_late

    item = _run(worker, _queue(ana))

    assert (item.state, asked) == ("failed", [])
    assert worker.rows[str(item.queue_run_id)].output["outcome"] == "error"
    assert _reports(ana) == [("failed", item.reason)]


def test_an_item_settled_while_it_is_checked_is_not_refused_as_well(
    worker: TaskWorker,
    runner: StoreRunner,
    triage: TeamAgent,
    ana: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    item = _queue(ana)
    monkeypatch.setattr(TeamPolicy, "can_delegate", _settle_as_if_late)

    _run(worker, item)

    assert (item.state, runner.seen) == ("failed", [])
    assert _reports(ana) == [("failed", item.reason)]


def _ends(runner: StoreRunner, monkeypatch: pytest.MonkeyPatch, end: Any) -> None:
    """Have the runner run nothing, and raise or return `end`."""

    async def run(*_: Any, **kwargs: Any) -> RunStop:
        if isinstance(end, BaseException):
            raise end
        return RunStop(kwargs["thread_id"], "r", end)

    monkeypatch.setattr(runner, "run_to_first_stop", run)


def _dispatch(runner: StoreRunner, item: TeamWork, ana: Any, queue: Any = None) -> RunStop:
    spec: Any = kernel_spec(run_work_item(TeamWork, runner, timeout=30.0, queue=queue))
    return async_to_sync(spec.service)(user=ana, data=WorkDispatch(work_item_id=item.pk))


@pytest.mark.parametrize(
    ("end", "says"),
    [
        (RunOutcome.ERROR, "run failed"),
        (RunOutcome.TIMED_OUT, "out of time"),
        (TimeoutError("secret"), "out of time"),
        (KeyError("secret"), "(KeyError)"),
        (ModuleNotFoundError("secret"), "(ModuleNotFoundError)"),
        (ImportError("secret"), "not set up for this work"),
        (asyncio.CancelledError("secret"), "stopped before it ended"),
    ],
)
def test_every_failed_run_leaves_a_reason_without_the_errors_text(
    worker: TaskWorker,
    runner: StoreRunner,
    triage: TeamAgent,
    ana: Any,
    monkeypatch: pytest.MonkeyPatch,
    end: Any,
    says: str,
) -> None:
    item = _queue(ana)
    _ends(runner, monkeypatch, end)

    if isinstance(end, BaseException):
        with pytest.raises(type(end)):
            _dispatch(runner, item, ana)
    else:
        assert _dispatch(runner, item, ana).outcome == end

    item.refresh_from_db()
    assert item.state == "failed"
    assert says in item.reason and "secret" not in item.reason
    assert "may have been done" not in item.reason


@pytest.mark.parametrize("breaks", ["check", "run"])
def test_a_reason_that_cannot_be_written_does_not_hide_the_error(
    worker: TaskWorker,
    runner: StoreRunner,
    triage: TeamAgent,
    ana: Any,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    breaks: str,
) -> None:
    update = QuerySet.update

    def refuses_reasons(rows: Any, **values: Any) -> int:
        if "reason" in values:
            raise OperationalError("no database")
        return update(rows, **values)

    item = _queue(ana)
    if breaks == "check":
        monkeypatch.setattr(TeamPolicy, "can_delegate", lambda *_: {}["the first error"])
    _ends(runner, monkeypatch, KeyError("the first error"))
    monkeypatch.setattr(QuerySet, "update", refuses_reasons)

    with pytest.raises(KeyError, match="the first error"):
        _dispatch(runner, item, ana, DefaultInboundQueue())

    item.refresh_from_db()
    assert (item.state, item.reason, _reports(ana)) == ("running", "", [])
    assert "no database" in caplog.text


@pytest.mark.parametrize("ends", [None, asyncio.CancelledError()])
def test_a_run_stopped_for_its_cancelled_item_stays_cancelled_however_the_runner_ends(
    worker: TaskWorker,
    runner: StoreRunner,
    triage: TeamAgent,
    ana: Any,
    monkeypatch: pytest.MonkeyPatch,
    ends: BaseException | None,
) -> None:
    run = runner.run_to_first_stop

    async def ends_otherwise(*args: Any, **kwargs: Any) -> RunStop:
        try:
            return await run(*args, **kwargs)
        except Exception:
            if ends is not None:
                raise ends from None
            return RunStop(kwargs["thread_id"], "r", RunOutcome.ERROR)

    runner.on_claim = lambda: TeamWork.objects.update(cancel_requested_at=timezone.now())
    monkeypatch.setattr(runner, "run_to_first_stop", ends_otherwise)
    item = _queue(ana)

    if ends is None:
        assert _dispatch(runner, item, ana).outcome == "cancelled"
    else:
        with pytest.raises(asyncio.CancelledError):
            _dispatch(runner, item, ana)

    item.refresh_from_db()
    assert (item.state, item.reason) == ("cancelled", "")


@pytest.mark.parametrize(
    ("end", "reason"),
    [
        (KeyError("secret"), "This work ended on an error (KeyError). None of it was done."),
        (TimeoutError("secret"), "This work ran out of time. None of it was done."),
        (RunOutcome.ERROR, "This work's run failed. None of it was done."),
        (RunOutcome.TIMED_OUT, "This work ran out of time. None of it was done."),
    ],
    ids=["raises", "raises-timeout", "returns-error", "returns-timed-out"],
)
def test_the_parent_is_told_once_of_a_run_that_was_never_begun(
    runner: StoreRunner,
    worker: TaskWorker,
    triage: TeamAgent,
    ana: Any,
    monkeypatch: pytest.MonkeyPatch,
    end: Any,
    reason: str,
) -> None:
    item = _queue(ana)
    _ends(runner, monkeypatch, end)

    if isinstance(end, BaseException):
        with pytest.raises(type(end), match="secret"):
            _dispatch(runner, item, ana, DefaultInboundQueue())
    else:
        assert _dispatch(runner, item, ana, DefaultInboundQueue()).outcome == end

    item.refresh_from_db()
    assert _reports(ana) == [("failed", item.reason)]
    assert (item.state, item.reason) == ("failed", reason)


def test_a_cancelled_worker_whose_run_was_never_begun_tells_no_one(
    runner: StoreRunner,
    worker: TaskWorker,
    triage: TeamAgent,
    ana: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    item = _queue(ana)
    _ends(runner, monkeypatch, asyncio.CancelledError("secret"))

    with pytest.raises(asyncio.CancelledError):
        _dispatch(runner, item, ana, DefaultInboundQueue())

    item.refresh_from_db()
    assert item.reason == "This work was stopped before it ended. None of it was done."
    assert (item.state, _reports(ana)) == ("failed", [])


@pytest.mark.parametrize("end", [KeyError("secret"), RunOutcome.ERROR], ids=["raises", "returns"])
@pytest.mark.parametrize(("meanwhile", "told"), [("cancelled", 0), ("settled", 1)])
def test_a_run_never_begun_of_an_item_that_ended_already_is_not_told_as_well(
    runner: StoreRunner,
    worker: TaskWorker,
    triage: TeamAgent,
    ana: Any,
    monkeypatch: pytest.MonkeyPatch,
    end: Any,
    meanwhile: str,
    told: int,
) -> None:
    item = _queue(ana)
    _ends(runner, monkeypatch, end)
    run = runner.run_to_first_stop

    async def ends_first(*args: Any, **kwargs: Any) -> RunStop:
        if meanwhile == "settled":
            await sync_to_async(_settle_as_if_late)()
        else:
            await TeamWork.objects.aupdate(state="cancelled")
        return await run(*args, **kwargs)

    monkeypatch.setattr(runner, "run_to_first_stop", ends_first)

    if isinstance(end, BaseException):
        with pytest.raises(KeyError):
            _dispatch(runner, item, ana, DefaultInboundQueue())
    else:
        _dispatch(runner, item, ana, DefaultInboundQueue())

    item.refresh_from_db()
    assert _reports(ana) == [("failed", item.reason)] * told


def test_a_run_never_begun_for_work_with_no_parent_tells_no_one(
    runner: StoreRunner,
    worker: TaskWorker,
    triage: TeamAgent,
    ana: Any,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    item = enqueue_work(TeamWork, "triage", "Go.", [("user", ana.pk)])
    _ends(runner, monkeypatch, KeyError("secret"))

    with pytest.raises(KeyError):
        _dispatch(runner, item, ana, DefaultInboundQueue())

    item.refresh_from_db()
    assert (item.state, _reports(ana)) == ("failed", [])
    assert "could not report" not in caplog.text


class _LeavesBehind:
    """A runner that gives up on a run it has not begun, which `begins` runs later."""

    def __init__(self, runner: StoreRunner, ends: Any, *, outside: bool = False) -> None:
        self.runner, self.ends, self.outside = runner, ends, outside
        self.left: list[tuple[Context, tuple[Any, ...], dict[str, Any]]] = []

    async def run_to_first_stop(self, *args: Any, **kwargs: Any) -> RunStop:
        context = copy_context()
        if self.outside:
            context.run(FIRST_RUN.set, None)
        self.left.append((context, args, kwargs))
        if isinstance(self.ends, BaseException):
            raise self.ends
        return RunStop(kwargs["thread_id"], "r", self.ends)

    def starts(self) -> asyncio.Task[RunStop]:
        """Start it, in the context a task started by the call has."""
        context, args, kwargs = self.left.pop()
        return asyncio.create_task(self.runner.run_to_first_stop(*args, **kwargs), context=context)

    async def begins(self) -> BaseException:
        """Run it to its end; what it raised."""
        [error] = await asyncio.gather(self.starts(), return_exceptions=True)
        assert isinstance(error, BaseException)
        return error


def _steward_left(ana: Any) -> None:
    """After the worker's checks, so that the lookup on the run's own claim refuses."""
    type(ana).objects.exclude(pk=ana.pk).update(email="")


def _gives_up(
    behind: _LeavesBehind,
    item: TeamWork,
    ana: Any,
    queue: Any,
    then: Callable[[], Any] | None = None,
) -> tuple[list[tuple[str, str]], BaseException | None]:
    """The job, and with `then` the run it left behind: what the job told, and the run raised."""
    spec: Any = kernel_spec(run_work_item(TeamWork, behind, timeout=30.0, queue=queue))
    raises = isinstance(behind.ends, BaseException)

    async def job() -> tuple[list[tuple[str, str]], BaseException | None]:
        with pytest.raises(type(behind.ends)) if raises else nullcontext():
            await spec.service(user=ana, data=WorkDispatch(work_item_id=item.pk))
        told = await sync_to_async(_reports)(ana)
        if then is None:
            return told, None
        await sync_to_async(then)()
        return told, await behind.begins()

    return async_to_sync(job)()


_GIVES_UP = pytest.mark.parametrize(
    "ends", [TimeoutError(), RunOutcome.TIMED_OUT], ids=["raises", "returns"]
)


@_GIVES_UP
@pytest.mark.parametrize("refused", [False, True], ids=["stopped", "refused"])
def test_a_run_left_behind_before_it_began_is_told_of_once(
    runner: StoreRunner,
    worker: TaskWorker,
    triage: TeamAgent,
    ana: Any,
    ends: Any,
    refused: bool,
) -> None:
    behind, item = _LeavesBehind(runner, ends), _queue(ana)
    then = (lambda: _steward_left(ana)) if refused else (lambda: None)

    told, error = _gives_up(behind, item, ana, DefaultInboundQueue(), then)

    item.refresh_from_db()
    assert told == _reports(ana) == [("failed", item.reason)]
    assert isinstance(error, PrincipalUnavailable) is refused
    assert ("before its run began" in str(error)) is not refused


@pytest.mark.parametrize(
    ("ends", "queued"),
    [(TimeoutError(), False), (RunOutcome.TIMED_OUT, False), (asyncio.CancelledError(), True)],
    ids=["raises-no-queue", "returns-no-queue", "cancelled"],
)
def test_a_run_left_behind_and_refused_is_told_where_the_job_told_no_one(
    runner: StoreRunner,
    worker: TaskWorker,
    triage: TeamAgent,
    ana: Any,
    ends: Any,
    queued: bool,
) -> None:
    behind, item = _LeavesBehind(runner, ends), _queue(ana)
    queue = DefaultInboundQueue() if queued else None

    told, error = _gives_up(behind, item, ana, queue, lambda: _steward_left(ana))

    assert isinstance(error, PrincipalUnavailable)
    assert (told, [outcome for outcome, _ in _reports(ana)]) == ([], ["failed"])


@_GIVES_UP
@pytest.mark.parametrize("refused", [False, True], ids=["stopped", "refused"])
def test_a_run_that_begins_while_the_jobs_end_is_written_is_told_of_once(
    runner: StoreRunner,
    worker: TaskWorker,
    triage: TeamAgent,
    ana: Any,
    monkeypatch: pytest.MonkeyPatch,
    ends: Any,
    refused: bool,
) -> None:
    """A refusal here stops waiting for the write it is inside of, and tells the parent itself."""
    behind, item = _LeavesBehind(runner, ends), _queue(ana)
    aupdate, errors = QuerySet.aupdate, []

    async def then_begins(rows: Any, **values: Any) -> int:
        written = await aupdate(rows, **values)
        if values.get("state") == "failed" and behind.left:
            if refused:
                await sync_to_async(_steward_left)(ana)
            errors.append(await behind.begins())
        return written

    monkeypatch.setattr(QuerySet, "aupdate", then_begins)
    monkeypatch.setattr(run_work_item_module, "_LAST_WRITE_SECONDS", 0.05)

    _gives_up(behind, item, ana, DefaultInboundQueue())

    assert [isinstance(error, PrincipalUnavailable) for error in errors] == [refused]
    assert [outcome for outcome, _ in _reports(ana)] == ["failed"]


def test_a_refusal_outside_the_context_of_the_call_is_told_by_the_run_and_the_job(
    runner: StoreRunner, worker: TaskWorker, triage: TeamAgent, ana: Any
) -> None:
    behind, item = _LeavesBehind(runner, RunOutcome.ERROR, outside=True), _queue(ana)

    async def refused_first(*args: Any, **kwargs: Any) -> RunStop:
        stop = await _LeavesBehind.run_to_first_stop(behind, *args, **kwargs)
        await sync_to_async(_steward_left)(ana)
        assert isinstance(await behind.begins(), PrincipalUnavailable)
        return stop

    behind.run_to_first_stop = refused_first

    _gives_up(behind, item, ana, DefaultInboundQueue())

    assert [outcome for outcome, _ in _reports(ana)] == ["failed", "failed"]


@_GIVES_UP
@pytest.mark.parametrize("again", [False, True], ids=["once", "and-a-second-run-stopped"])
def test_a_run_that_begins_before_the_jobs_end_is_written_is_told_by_the_run_alone(
    runner: StoreRunner,
    worker: TaskWorker,
    triage: TeamAgent,
    ana: Any,
    monkeypatch: pytest.MonkeyPatch,
    ends: Any,
    again: bool,
) -> None:
    reached, landed = asyncio.Event(), asyncio.Event()

    async def answers_once_the_job_has_written(*_: Any) -> ModelResponse:
        reached.set()
        await landed.wait()
        return ModelResponse([TextPart("done")])

    runner.mounts["support"] = (FunctionModel(answers_once_the_job_has_written), ())
    behind, item = _LeavesBehind(runner, ends), _queue(ana)
    spec: Any = kernel_spec(
        run_work_item(TeamWork, behind, timeout=30.0, queue=DefaultInboundQueue())
    )
    aupdate, runs, stopped = QuerySet.aupdate, [], []

    async def begins_first(rows: Any, **values: Any) -> int:
        if values.get("state") != "failed":
            return await aupdate(rows, **values)
        if again:
            behind.left *= 2
        runs.append(behind.starts())
        await asyncio.wait_for(reached.wait(), 5)
        written = await aupdate(rows, **values)
        if behind.left:
            stopped.append(str(await behind.begins()))
        landed.set()
        return written

    monkeypatch.setattr(QuerySet, "aupdate", begins_first)

    async def job() -> None:
        with pytest.raises(TimeoutError) if isinstance(ends, TimeoutError) else nullcontext():
            await spec.service(user=ana, data=WorkDispatch(work_item_id=item.pk))
        await runs.pop()

    async_to_sync(job)()

    item.refresh_from_db()
    assert stopped == ["This work was cancelled or settled before its run began."] * again
    assert item.state == "failed"
    assert _reports(ana) == [("ok", "done")]


def test_a_run_left_behind_and_refused_after_a_cancel_tells_no_one(
    runner: StoreRunner, worker: TaskWorker, triage: TeamAgent, ana: Any
) -> None:
    behind, item = _LeavesBehind(runner, RunOutcome.COMPLETED), _queue(ana)

    async def cancelled_first(*args: Any, **kwargs: Any) -> RunStop:
        stop = await _LeavesBehind.run_to_first_stop(behind, *args, **kwargs)
        await TeamWork.objects.aupdate(state="cancelled")
        return stop

    behind.run_to_first_stop = cancelled_first

    told, error = _gives_up(behind, item, ana, DefaultInboundQueue(), lambda: _steward_left(ana))

    item.refresh_from_db()
    assert isinstance(error, PrincipalUnavailable)
    assert (item.state, told, _reports(ana)) == ("cancelled", [], [])


class _BreaksBeingPrepared(AbstractCapability[Any]):
    async def for_run(self, ctx: Any) -> AbstractCapability[Any]:
        raise KeyError("secret")


class _BreaksAroundTheRun(AbstractCapability[Any]):
    async def wrap_run(self, ctx: Any, *, handler: Any) -> Any:
        raise KeyError("secret")


class _ToolsetBreaks(FunctionToolset[Any]):
    async def for_run(self, ctx: Any) -> FunctionToolset[Any]:
        raise KeyError("secret")


@pytest.mark.parametrize(
    ("mounted", "toolsets"),
    [
        ([_BreaksBeingPrepared()], []),
        ([], [_ToolsetBreaks()]),
        ([_BreaksAroundTheRun()], []),
    ],
    ids=["capability-for-run", "toolset-for-run", "mounted-wrap-run"],
)
def test_a_run_that_fails_while_it_is_prepared_is_not_reported_to_the_parent(
    worker: TaskWorker,
    runner: StoreRunner,
    triage: TeamAgent,
    ana: Any,
    mounted: list[Any],
    toolsets: list[Any],
) -> None:
    runner.mounted, runner.mounts["support"] = mounted, (SAYS_DONE, toolsets)
    item = _queue(ana)

    with pytest.raises(KeyError):
        _dispatch(runner, item, ana, DefaultInboundQueue())

    item.refresh_from_db()
    assert item.reason == "This work ended on an error (KeyError). Part of it may have been done."
    assert (item.state, _reports(ana)) == ("failed", [])
