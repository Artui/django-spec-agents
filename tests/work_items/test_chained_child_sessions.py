from __future__ import annotations

from typing import Any

import pytest
from asgiref.sync import async_to_sync, sync_to_async
from pydantic_ai import Agent
from pydantic_ai.messages import ModelResponse, TextPart
from pydantic_ai.models.function import FunctionModel

from django_spec_agents import AgentDeps
from django_spec_agents.child_sessions.child_lineage import ChildLineage
from django_spec_agents.child_sessions.child_sessions_toolset import ChildSessionsToolset
from django_spec_agents.child_sessions.types.child_session import ChildSession
from django_spec_agents.child_sessions.types.child_session_limits import ChildSessionLimits
from django_spec_agents.child_sessions.types.child_session_receipt import ChildSessionReceipt
from django_spec_agents.child_sessions.waking_inbound_queue import WakingInboundQueue
from django_spec_agents.contrib.store.default_child_session_index import DefaultChildSessionIndex
from django_spec_agents.contrib.store.default_inbound_queue import DefaultInboundQueue
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.contrib.store.models.stored_conversation import StoredConversation
from django_spec_agents.contrib.store.models.stored_thread_run import StoredThreadRun
from django_spec_agents.named_agents.act_as_named_agent import act_as_named_agent
from django_spec_agents.persistence.types.run_end_reason import RunEndReason
from django_spec_agents.persistence.types.thread_ref import ThreadRef
from django_spec_agents.persistence.types.thread_run_status import ThreadRunStatus
from django_spec_agents.testing import tool_calling_model
from django_spec_agents.work_items import WorkQueue
from django_spec_agents.work_items.enqueue_work import enqueue_work
from django_spec_agents.work_items.queued_children import QueuedChildren
from tests.headless.task_worker import TaskWorker
from tests.named_agents.testapp.models import (
    CLOSED,
    QUEUES,
    TeamAgent,
    TeamPolicy,
    TeamWork,
)
from tests.work_items.runner import StoreRunner, in_chat, request_of

pytestmark = pytest.mark.django_db(transaction=True)

HERE = ThreadRef("chat", "main")
START = {"agent": "research", "prompt": "Look."}


def _toolset(
    runner: StoreRunner,
    *,
    named_agents: Any = None,
    limits: Any = None,
    items: Any = TeamWork,
    queue: Any = None,
) -> ChildSessionsToolset:
    return ChildSessionsToolset(
        "main",
        agents={"research": "Finds things out."},
        runner=runner,
        index=DefaultChildSessionIndex(DefaultRunStore()),
        queue=queue or DefaultInboundQueue(),
        limits=limits or ChildSessionLimits(timeout=30.0),
        named_agents={"research": "research"} if named_agents is None else named_agents,
        work_items=items,
    )


def _deps(user: Any, *, chained: bool = True) -> AgentDeps:
    deps = AgentDeps(user=user, call_context={"request": request_of(user)})
    return act_as_named_agent(deps, TeamAgent, "triage") if chained else deps


def _call(toolset: Any, tool: str, args: Any, deps: AgentDeps, **kwargs: Any) -> Any:
    [answer] = async_to_sync(in_chat)(toolset, tool_calling_model(tool, args), deps, **kwargs)
    return answer


def _queue(ana: Any, parent: ThreadRef | None = HERE) -> TeamWork:
    return enqueue_work(TeamWork, "research", "x", [("user", ana.pk)], parent=parent)


def _run(worker: TaskWorker, item: TeamWork) -> None:
    assert item.queue_run_id is not None
    worker.run(item.queue_run_id)


def test_a_child_of_a_named_agent_is_queued_with_its_own_agent_in_front(
    worker: TaskWorker, runner: StoreRunner, triage: TeamAgent, research: TeamAgent, ana: Any
) -> None:
    receipt = _call(_toolset(runner), "start_session", START, _deps(ana))

    item = TeamWork.objects.get()
    assert receipt == ChildSessionReceipt("research", item.thread_id, None)
    assert receipt.handle is None
    assert item.chain == [["agent", "research"], ["agent", "triage"], ["user", str(ana.pk)]]
    assert (item.source, item.parent, runner.started) == ("agent", HERE, [])


def test_a_queued_child_keeps_its_parents_tools_as_its_bound(
    worker: TaskWorker, runner: StoreRunner, triage: TeamAgent, research: TeamAgent, ana: Any
) -> None:
    offered: list[list[str]] = []
    done = runner.mounts["research"][0].function
    assert done is not None

    def model(messages: Any, info: Any) -> Any:
        offered.append([tool.name for tool in info.function_tools])
        return done(messages, info)

    runner.mounts["research"] = (FunctionModel(model), ())
    _call(_toolset(runner), "start_session", START, _deps(ana))
    item = TeamWork.objects.get()
    _run(worker, item)

    assert item.get_lineage().depth == 1
    assert "start_session" in (item.get_lineage().tools or [])
    assert offered == [[]]


@pytest.mark.parametrize(
    ("case", "refused"),
    [
        ("unmapped", "agent"),
        ("no-work-items", "agent"),
        ("missing", "principal"),
        ("disabled", "principal"),
        ("mismatched", "agent"),
        ("policy", "can_delegate"),
        ("cap", "max_chain_length"),
    ],
)
def test_a_child_that_may_not_be_a_named_agents_queues_nothing(
    worker: TaskWorker,
    runner: StoreRunner,
    triage: TeamAgent,
    research: TeamAgent,
    ana: Any,
    case: str,
    refused: str,
) -> None:
    toolset = _toolset(runner)
    if case == "unmapped":
        toolset = _toolset(runner, named_agents={})
    elif case == "no-work-items":
        toolset = _toolset(runner, named_agents={}, items=None)
    elif case == "missing":
        toolset = _toolset(runner, named_agents={"research": "absent"})
    elif case == "disabled":
        TeamAgent.objects.filter(handle="research").update(enabled=False)
    elif case == "mismatched":
        TeamAgent.objects.filter(handle="research").update(agent_id="other")
    elif case == "policy":
        CLOSED.add("research")
    else:
        QUEUES["team"] = WorkQueue(worker, "work", max_chain_length=1)

    refusal = _call(toolset, "start_session", START, _deps(ana))

    assert refusal.refused == refused
    assert refusal.reason
    assert (worker.rows, TeamWork.objects.count(), runner.started) == ({}, 0, [])


def test_a_chained_run_of_someone_elses_starts_nothing(
    worker: TaskWorker,
    runner: StoreRunner,
    triage: TeamAgent,
    research: TeamAgent,
    ana: Any,
    sponsor: Any,
) -> None:
    deps = _deps(ana)
    deps.user = sponsor

    assert _call(_toolset(runner), "start_session", START, deps).refused == "principal"
    assert (worker.rows, runner.started) == ({}, [])


def test_a_run_with_no_named_agent_starts_its_child_as_before(
    worker: TaskWorker, runner: StoreRunner, research: TeamAgent, ana: Any
) -> None:
    receipt = _call(_toolset(runner), "start_session", START, _deps(ana, chained=False))

    assert receipt == ChildSessionReceipt("research", "c-direct", "r-direct")
    assert receipt.handle is None
    [start] = runner.started
    assert (start["agent_id"], start["principal"], start["parent"]) == ("research", ana, HERE)
    assert start["lineage"].chain == []
    assert "chain" not in start["lineage"].to_json()
    assert not TeamWork.objects.exists()


def test_the_mapping_is_checked_when_the_toolset_is_built(runner: StoreRunner) -> None:
    with pytest.raises(ValueError, match="needs work_items"):
        _toolset(runner, items=None)
    with pytest.raises(ValueError, match=r"does not list: \['writer'\]"):
        _toolset(runner, named_agents={"writer": "w"})


@pytest.mark.parametrize("limit", ["max_running_per_thread", "max_running_per_user"])
def test_items_still_queued_count_against_the_limits(
    worker: TaskWorker,
    runner: StoreRunner,
    triage: TeamAgent,
    research: TeamAgent,
    ana: Any,
    limit: str,
) -> None:
    toolset = _toolset(runner, limits=ChildSessionLimits(timeout=30.0, **{limit: 1}))
    _queue(ana)

    assert _call(toolset, "start_session", START, _deps(ana)).refused == limit
    assert TeamWork.objects.count() == 1


def test_an_item_with_no_parent_or_of_someone_else_holds_no_slot(
    worker: TaskWorker,
    runner: StoreRunner,
    triage: TeamAgent,
    research: TeamAgent,
    ana: Any,
    sponsor: Any,
) -> None:
    limits = ChildSessionLimits(timeout=30.0, max_running_per_user=1, max_running_per_thread=1)
    _queue(ana, None)
    _queue(sponsor)

    receipt = _call(_toolset(runner, limits=limits), "start_session", START, _deps(ana))

    assert isinstance(receipt, ChildSessionReceipt)


def test_a_child_is_listed_once_from_the_queue_to_its_end(
    worker: TaskWorker, runner: StoreRunner, triage: TeamAgent, research: TeamAgent, ana: Any
) -> None:
    toolset, deps = _toolset(runner), _deps(ana)
    item = _queue(ana)

    assert _call(toolset, "list_tasks", {}, deps) == [
        ChildSession(item.thread, ThreadRunStatus.RUNNING)
    ]
    assert _call(toolset, "check_task", {"thread_id": item.thread_id}, deps).live
    TeamWork.objects.update(state="running")
    assert _call(toolset, "check_task", {"thread_id": item.thread_id}, deps).live
    TeamWork.objects.update(state="queued")
    _run(worker, item)
    assert _call(toolset, "list_tasks", {}, deps) == [
        ChildSession(item.thread, ThreadRunStatus.IDLE)
    ]


def test_a_running_item_its_conversation_shows_is_not_listed_twice(
    worker: TaskWorker, runner: StoreRunner, triage: TeamAgent, research: TeamAgent, ana: Any
) -> None:
    item = _queue(ana)
    _run(worker, item)
    TeamWork.objects.update(state="running")

    assert len(_call(_toolset(runner), "list_tasks", {}, _deps(ana))) == 1


def test_a_child_the_worker_refused_or_lost_reads_failed_and_holds_no_slot(
    worker: TaskWorker, runner: StoreRunner, triage: TeamAgent, research: TeamAgent, ana: Any
) -> None:
    refused, lost = _queue(ana), _queue(ana)
    CLOSED.add("research")
    _run(worker, refused)
    CLOSED.clear()
    assert lost.queue_run_id is not None
    worker.rows[lost.queue_run_id].state = "AUTHORIZATION_LAPSED"
    limits = ChildSessionLimits(timeout=30.0, max_running_per_user=1, max_running_per_thread=1)
    toolset = _toolset(runner, limits=limits)

    assert _call(toolset, "list_tasks", {}, _deps(ana)) == [
        ChildSession(refused.thread, ThreadRunStatus.FAILED, reason=RunEndReason.ERROR),
        ChildSession(lost.thread, ThreadRunStatus.FAILED, reason=RunEndReason.INTERRUPTED),
    ]
    receipt = _call(toolset, "start_session", START, _deps(ana))
    assert isinstance(receipt, ChildSessionReceipt)


def test_a_cancelled_child_that_waited_for_its_worker_never_runs(
    worker: TaskWorker, runner: StoreRunner, triage: TeamAgent, research: TeamAgent, ana: Any
) -> None:
    item = _queue(ana)

    answer = _call(_toolset(runner), "cancel_task", {"thread_id": item.thread_id}, _deps(ana))
    _run(worker, item)

    item.refresh_from_db()
    assert answer == "cancelled 1 running session(s)"
    assert (item.state, runner.seen) == ("cancelled", [])
    assert _call(_toolset(runner), "list_tasks", {}, _deps(ana)) == []


def test_cancelling_a_child_a_worker_has_goes_through_the_runner_and_reaches_its_queued_child(
    worker: TaskWorker, runner: StoreRunner, triage: TeamAgent, research: TeamAgent, ana: Any
) -> None:
    child = _queue(ana)
    TeamWork.objects.update(state="running")
    grandchild = _queue(ana, child.thread)
    others = _queue(ana, ThreadRef("elsewhere", "main"))

    answer = _call(_toolset(runner), "cancel_task", {"thread_id": child.thread_id}, _deps(ana))

    grandchild.refresh_from_db()
    others.refresh_from_db()
    assert answer == "cancelled 2 running session(s)"
    assert runner.cancelled == [grandchild.thread_id, child.thread_id]
    assert (grandchild.state, others.state) == ("cancelled", "queued")


@pytest.mark.parametrize("linked", [True, False])
def test_a_thread_with_no_parent_is_not_offered_a_question_to_it(
    runner: StoreRunner, ana: Any, linked: bool
) -> None:
    offered: list[str] = []

    def model(messages: Any, info: Any) -> Any:
        offered.extend(tool.name for tool in info.function_tools)
        return runner.mounts["support"][0].function(messages, info)

    lineage = ChildLineage(HERE, HERE if linked else None, 1, None)
    agent = Agent(FunctionModel(model), toolsets=[_toolset(runner)])
    async_to_sync(agent.run)(
        "go", deps=_deps(ana, chained=False), conversation_id="c", capabilities=[lineage]
    )

    assert ("ask_parent" in offered) is linked


def _waking(runner: StoreRunner) -> WakingInboundQueue:
    stores = {"research": runner.store("research")}
    return WakingInboundQueue(DefaultInboundQueue(), runner, DefaultRunStore(), 30.0, stores)


@pytest.mark.parametrize("tool", ["message_task", "answer_task"])
@pytest.mark.parametrize(
    ("state", "why"),
    [("queued", "not started"), ("running", "not started"), ("refused", "never ran")],
)
def test_a_child_with_no_conversation_yet_takes_no_message_and_is_not_woken(
    worker: TaskWorker,
    runner: StoreRunner,
    triage: TeamAgent,
    research: TeamAgent,
    ana: Any,
    tool: str,
    state: str,
    why: str,
) -> None:
    waking = _waking(runner)
    item = _queue(ana)
    TeamWork.objects.update(state=state)
    said = {"message_task": "message", "answer_task": "answer"}[tool]

    toolset = _toolset(runner, queue=waking)
    refusal = _call(toolset, tool, {"thread_id": item.thread_id, said: "Hurry."}, _deps(ana))

    pending = async_to_sync(waking.pending)(item.thread, request=request_of(ana))
    assert (runner.started, pending) == ([], [])
    assert refusal.refused == "thread_id"
    assert why in refusal.reason


def test_a_child_that_ran_takes_a_message_and_wakes_with_its_chain(
    worker: TaskWorker, runner: StoreRunner, triage: TeamAgent, research: TeamAgent, ana: Any
) -> None:
    item = _queue(ana)
    _run(worker, item)

    toolset = _toolset(runner, queue=_waking(runner))
    said = {"thread_id": item.thread_id, "message": "More."}
    answer = _call(toolset, "message_task", said, _deps(ana))

    assert answer == f"sent to {item.thread_id}"
    [start] = runner.started
    assert (start["thread_id"], start["lineage"].chain) == (item.thread_id, item.chain)


def test_a_principal_with_no_chain_starts_no_child(
    worker: TaskWorker, runner: StoreRunner, ana: Any, sponsor: Any
) -> None:
    deps = AgentDeps(user=ana, principal=sponsor, call_context={"request": request_of(ana)})

    refusal = _call(_toolset(runner), "start_session", START, deps)

    assert getattr(refusal, "refused", None) == "principal"
    assert (worker.rows, runner.started) == ({}, [])


def test_items_under_a_thread_of_another_scope_are_not_listed(
    worker: TaskWorker, runner: StoreRunner, research: TeamAgent, ana: Any
) -> None:
    _queue(ana, ThreadRef("chat", "elsewhere"))

    assert _call(_toolset(runner), "list_tasks", {}, _deps(ana, chained=False)) == []


@pytest.mark.parametrize("other", ["requester", "agent"])
def test_only_the_requesters_item_of_that_agent_is_cancelled(
    worker: TaskWorker, research: TeamAgent, ana: Any, sponsor: Any, other: str
) -> None:
    item, queued = _queue(ana), QueuedChildren(TeamWork)
    thread = ThreadRef(item.thread_id, "support") if other == "agent" else item.thread

    assert not queued.cancel(thread, sponsor if other == "requester" else ana)
    item.refresh_from_db()
    assert item.state == "queued"
    assert queued.cancel(item.thread, ana)


@pytest.mark.parametrize("when", ["checking", "claimed", "claimed-and-not-raised"])
def test_a_cancel_between_the_worker_and_the_run_stops_it_and_says_so(
    worker: TaskWorker,
    runner: StoreRunner,
    triage: TeamAgent,
    research: TeamAgent,
    ana: Any,
    monkeypatch: pytest.MonkeyPatch,
    when: str,
) -> None:
    item, answers, asked = _queue(ana), [], []
    deps, toolset = _deps(ana), _toolset(runner)

    def cancel(*_: Any) -> bool:
        answers.append(_call(toolset, "cancel_task", {"thread_id": item.thread_id}, deps))
        return True

    def model(*_: Any) -> ModelResponse:
        asked.append("model")
        return ModelResponse([TextPart("done")])

    runner.mounts["research"], runner.holds = (FunctionModel(model), ()), False
    if when == "checking":
        monkeypatch.setattr(TeamPolicy, "can_delegate", cancel)
    else:
        runner.on_claim, runner.quiet = cancel, when != "claimed"
    _run(worker, item)

    item.refresh_from_db()
    assert answers == ["asked 1 session(s) to stop, still running"]
    assert (item.state, asked) == ("cancelled", [])
    assert len(runner.seen) == (when != "checking")
    assert item.queue_run_id is not None
    assert worker.rows[item.queue_run_id].output["outcome"] == "cancelled"
    pending = async_to_sync(DefaultInboundQueue().pending)(HERE, request=request_of(ana))
    assert pending == []


@pytest.mark.parametrize(
    ("holds", "answer", "during", "after", "outcome"),
    [
        (False, "asked 1 session(s) to stop, still running", "running", "done", "completed"),
        (True, "cancelled 1 running session(s)", "cancelled", "cancelled", "cancelled"),
    ],
    ids=["not-stopped", "stopped"],
)
def test_cancelling_a_run_that_goes_on_says_what_the_item_then_shows(
    worker: TaskWorker,
    runner: StoreRunner,
    triage: TeamAgent,
    research: TeamAgent,
    ana: Any,
    holds: bool,
    answer: str,
    during: str,
    after: str,
    outcome: str,
) -> None:
    item, seen = _queue(ana), []
    deps, toolset, runner.holds = _deps(ana), _toolset(runner), holds

    def cancel() -> None:
        seen.append(_call(toolset, "cancel_task", {"thread_id": item.thread_id}, deps))
        seen.append(TeamWork.objects.get().state)

    async def model(*_: Any) -> ModelResponse:
        await sync_to_async(cancel)()
        return ModelResponse([TextPart("done")])

    runner.mounts["research"] = (FunctionModel(model), ())
    _run(worker, item)

    item.refresh_from_db()
    assert (seen, item.state) == ([answer, during], after)
    assert item.queue_run_id is not None
    assert worker.rows[item.queue_run_id].output["outcome"] == outcome


@pytest.mark.parametrize("holds", [True, False])
def test_a_run_that_ends_while_it_is_cancelled_is_not_counted(
    worker: TaskWorker,
    runner: StoreRunner,
    triage: TeamAgent,
    research: TeamAgent,
    ana: Any,
    monkeypatch: pytest.MonkeyPatch,
    holds: bool,
) -> None:
    async def ends(*_: Any) -> bool:
        await TeamWork.objects.aupdate(state="done")
        return holds

    item = _queue(ana)
    TeamWork.objects.update(state="running")
    monkeypatch.setattr(runner, "cancel", ends)

    answer = _call(_toolset(runner), "cancel_task", {"thread_id": item.thread_id}, _deps(ana))

    item.refresh_from_db()
    assert (answer, item.state) == ("cancelled 0 running session(s)", "done")


def test_cancelling_a_later_run_of_an_items_thread_leaves_the_item_as_it_ended(
    worker: TaskWorker, runner: StoreRunner, triage: TeamAgent, research: TeamAgent, ana: Any
) -> None:
    item = _queue(ana)
    _run(worker, item)

    answer = _call(_toolset(runner), "cancel_task", {"thread_id": item.thread_id}, _deps(ana))

    item.refresh_from_db()
    assert (answer, item.state) == ("cancelled 1 running session(s)", "done")


def test_cancelling_a_tree_counts_what_was_cancelled_apart_from_what_goes_on(
    worker: TaskWorker, runner: StoreRunner, triage: TeamAgent, research: TeamAgent, ana: Any
) -> None:
    child = _queue(ana)
    grandchild = _queue(ana, child.thread)
    TeamWork.objects.update(state="running")
    queued, runner.holds = _queue(ana, child.thread), False

    answer = _call(_toolset(runner), "cancel_task", {"thread_id": child.thread_id}, _deps(ana))

    states = dict(TeamWork.objects.values_list("pk", "state"))
    assert answer == ("cancelled 1 running session(s); asked 2 session(s) to stop, still running")
    assert states == {child.pk: "running", grandchild.pk: "running", queued.pk: "cancelled"}


@pytest.mark.parametrize(
    ("state", "reason", "listed"),
    [
        ("failed", "This work could not be checked.", 1),
        (
            "failed",
            "This work stopped before it said how it ended. Part of it may have been done.",
            1,
        ),
        ("failed", "", 0),
        ("cancelled", "This work could not be checked.", 0),
    ],
    ids=["unchecked", "stranded", "before-reasons", "cancelled"],
)
def test_an_item_stored_by_an_older_release_is_listed_as_it_was(
    worker: TaskWorker,
    runner: StoreRunner,
    triage: TeamAgent,
    research: TeamAgent,
    ana: Any,
    state: str,
    reason: str,
    listed: int,
) -> None:
    item = _queue(ana)
    TeamWork.objects.update(state=state, reason=reason)

    failed = ChildSession(item.thread, ThreadRunStatus.FAILED, reason=RunEndReason.ERROR)
    assert _call(_toolset(runner), "list_tasks", {}, _deps(ana)) == [failed] * listed


def test_an_item_whose_run_failed_is_not_listed_once_its_conversation_is_gone(
    worker: TaskWorker, runner: StoreRunner, triage: TeamAgent, research: TeamAgent, ana: Any
) -> None:
    def breaks(*_: Any) -> ModelResponse:
        raise ValueError("model down")

    item = _queue(ana)
    runner.mounts["research"] = (FunctionModel(breaks), ())
    _run(worker, item)
    item.refresh_from_db()
    assert item.state == "failed" and item.reason
    assert len(_call(_toolset(runner), "list_tasks", {}, _deps(ana))) == 1

    StoredThreadRun.objects.filter(thread_id=item.thread_id).delete()
    StoredConversation.objects.filter(thread_id=item.thread_id).delete()

    assert _call(_toolset(runner), "list_tasks", {}, _deps(ana)) == []
