from __future__ import annotations

import time
from typing import Any

import pytest
from asgiref.sync import async_to_sync
from django.core.exceptions import ImproperlyConfigured
from django_service_specs import (
    ActingFor,
    NotPermitted,
    PermissionCheck,
    PrincipalUnavailable,
    ServiceSpec,
    kernel_spec,
)
from pydantic_ai.messages import ModelResponse, ToolCallPart
from pydantic_ai.models.function import FunctionModel
from pydantic_ai.toolsets import ApprovalRequiredToolset, FunctionToolset
from pydantic_ai_harness.memory import Memory

from django_spec_agents import AgentDeps, memory_namespace_for_run
from django_spec_agents.contrib.store.default_inbound_queue import DefaultInboundQueue
from django_spec_agents.contrib.store.default_memory_store import DefaultMemoryStore
from django_spec_agents.contrib.store.models import StoredMemory
from django_spec_agents.headless.types.headless_runner import HeadlessRunner
from django_spec_agents.persistence.types.thread_ref import ThreadRef
from django_spec_agents.spec_tools import SpecToolset
from django_spec_agents.testing import tool_calling_model
from django_spec_agents.work_items.enqueue_work import enqueue_work
from django_spec_agents.work_items.run_work_item import run_work_item
from tests.headless.task_worker import TaskWorker
from tests.named_agents.testapp.models import (
    CLOSED,
    Bot,
    TeamAgent,
    TeamPolicy,
    TeamWork,
)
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
    worker: TaskWorker, runner: StoreRunner, triage: TeamAgent, sponsor: Any
) -> None:
    Bot.objects.update(may_refund=True)
    refunded: list[Any] = []
    runner.mounts["support"] = (tool_calling_model("refund"), [_refunds(refunded)])

    assert _run(worker, _queue(sponsor)).state == "failed"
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
    sponsor: Any,
    lost: str,
) -> None:
    item = _queue(ana, ("agent", "triage"), agent="research")
    if lost == "deactivated":
        type(sponsor).objects.filter(pk=sponsor.pk).update(is_active=False)
    elif lost == "invalid":
        type(sponsor).objects.filter(pk=sponsor.pk).update(email="")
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
    worker: TaskWorker, triage: TeamAgent, ana: Any, sponsor: Any
) -> None:
    item = _queue(ana)

    for actor, pk in ((sponsor, item.pk), (ana, item.pk + 1)):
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

    assert _run(worker, _queue(ana)).state == "failed"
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


def test_a_parked_thread_whose_sponsor_left_does_not_run_again(
    worker: TaskWorker, runner: StoreRunner, triage: TeamAgent, ana: Any, sponsor: Any
) -> None:
    item = _park(worker, runner, ana)
    type(sponsor).objects.filter(pk=sponsor.pk).update(email="")

    with pytest.raises(PrincipalUnavailable, match="no sponsor who may answer"):
        async_to_sync(runner.run)("support", item.thread_id, ana)

    [(outcome, reason)] = _reports(ana)
    assert outcome == "failed"
    assert "no sponsor who may answer" in reason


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
    monkeypatch.setattr(TeamPolicy, "sponsor_valid", breaks)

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

    monkeypatch.setattr(TeamPolicy, "sponsor_valid", slowly)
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
