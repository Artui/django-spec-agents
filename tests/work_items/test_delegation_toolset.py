from __future__ import annotations

from typing import Any

import pytest
from asgiref.sync import async_to_sync
from django.contrib.auth.models import AnonymousUser
from django_service_specs import Impersonating
from pydantic_ai import Agent, DeferredToolRequests, DeferredToolResults, ToolApproved
from pydantic_ai.messages import (
    ModelMessagesTypeAdapter,
    ModelResponse,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
)
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.toolsets import FunctionToolset

from django_spec_agents import AgentDeps
from django_spec_agents.child_sessions.child_lineage import ChildLineage
from django_spec_agents.child_sessions.types.child_session_receipt import ChildSessionReceipt
from django_spec_agents.child_sessions.types.child_session_refusal import ChildSessionRefusal
from django_spec_agents.named_agents.act_as_named_agent import act_as_named_agent
from django_spec_agents.persistence.types.thread_ref import ThreadRef
from django_spec_agents.testing import tool_calling_model
from django_spec_agents.work_items import WorkQueue
from django_spec_agents.work_items.delegation_toolset import DelegationToolset
from tests.headless.task_worker import TaskWorker
from tests.named_agents.testapp.models import CLOSED, QUEUES, TeamAgent, TeamWork
from tests.work_items.runner import StoreRunner, in_chat

pytestmark = pytest.mark.django_db(transaction=True)


def _delegate(deps: AgentDeps, handle: str = "triage", **kwargs: Any) -> Any:
    toolset = DelegationToolset("main", work_items=TeamWork)
    model = tool_calling_model("delegate_to", {"handle": handle, "task": "Sort it."})
    [answer] = async_to_sync(in_chat)(toolset, model, deps, **kwargs)
    return answer


def _nothing_queued(worker: TaskWorker) -> bool:
    return (worker.rows, TeamWork.objects.count()) == ({}, 0)


def test_a_mentioned_agent_gets_the_work_with_the_person_behind_it(
    worker: TaskWorker, triage: TeamAgent, ana: Any
) -> None:
    receipt = _delegate(AgentDeps(user=ana, mentioned_agents=("triage",)))

    item = TeamWork.objects.get()
    assert receipt == ChildSessionReceipt("support", item.thread_id, None, handle="triage")
    assert item.chain == [["agent", "triage"], ["user", str(ana.pk)]]
    assert (item.task, item.source, item.parent) == ("Sort it.", "chat", ThreadRef("chat", "main"))
    lineage = item.get_lineage()
    assert (lineage.root, lineage.depth, lineage.tools) == (ThreadRef("chat", "main"), 1, None)
    assert item.parent_run_id is not None


def test_the_stored_receipt_names_the_agent_an_approval_changed_the_call_to(
    worker: TaskWorker, triage: TeamAgent, research: TeamAgent, ana: Any
) -> None:
    agent = Agent(
        tool_calling_model("delegate_to", {"handle": "triage", "task": "Sort it."}),
        toolsets=[DelegationToolset("main", work_items=TeamWork).approval_required()],
        output_type=[str, DeferredToolRequests],
    )
    deps = AgentDeps(user=ana, mentioned_agents=("triage", "research"))
    asked = async_to_sync(agent.run)("go", deps=deps, conversation_id="chat")
    assert isinstance(asked.output, DeferredToolRequests)
    [call] = asked.output.approvals
    assert TeamWork.objects.count() == 0
    edited = ToolApproved(override_args={"handle": "research", "task": "Sort it."})

    done = async_to_sync(agent.run)(
        deps=deps,
        conversation_id="chat",
        message_history=asked.all_messages(),
        deferred_tool_results=DeferredToolResults(approvals={call.tool_call_id: edited}),
    )

    stored = ModelMessagesTypeAdapter.validate_json(done.all_messages_json())
    parts = [part for message in stored for part in message.parts]
    [kept] = [part for part in parts if isinstance(part, ToolCallPart)]
    [answer] = [part for part in parts if isinstance(part, ToolReturnPart)]
    assert TeamWork.objects.get().chain[0] == ["agent", "research"]
    assert kept.args_as_dict()["handle"] == "triage"
    assert answer.model_response_object()["handle"] == "research"


def test_an_agent_that_delegates_stays_in_the_chain(
    worker: TaskWorker, triage: TeamAgent, research: TeamAgent, ana: Any
) -> None:
    deps = act_as_named_agent(
        AgentDeps(user=ana, mentioned_agents=("research",)), TeamAgent, "triage"
    )
    root = ThreadRef("root", "main")
    child = ChildLineage(root, root, 2, None)

    _delegate(deps, "research", capabilities=[child])

    item = TeamWork.objects.get()
    assert item.chain == [["agent", "research"], ["agent", "triage"], ["user", str(ana.pk)]]
    assert item.source == "agent"
    assert (item.get_lineage().root, item.get_lineage().depth) == (root, 3)


def test_delegating_past_the_cap_answers_the_model_and_queues_nothing(
    worker: TaskWorker, triage: TeamAgent, research: TeamAgent, ana: Any
) -> None:
    QUEUES["team"] = WorkQueue(worker, "work", max_chain_length=1)
    deps = act_as_named_agent(
        AgentDeps(user=ana, mentioned_agents=("research",)), TeamAgent, "triage"
    )

    refusal = _delegate(deps, "research")

    assert refusal == ChildSessionRefusal(
        "max_chain_length", "This work would pass through more than 1 agents."
    )
    assert _nothing_queued(worker)


@pytest.mark.parametrize(("mentioned", "offered"), [((), []), (("triage",), ["delegate_to"])])
def test_the_tool_is_offered_only_when_an_agent_was_mentioned(
    ana: Any, mentioned: tuple[str, ...], offered: list[str]
) -> None:
    seen: list[list[str]] = []

    def model(messages: Any, info: AgentInfo) -> ModelResponse:
        seen.append([tool.name for tool in info.function_tools])
        return ModelResponse([TextPart("ok")])

    agent = Agent(FunctionModel(model), toolsets=[DelegationToolset("main", work_items=TeamWork)])
    async_to_sync(agent.run)("go", deps=AgentDeps(user=ana, mentioned_agents=mentioned))

    assert seen == [offered]


def test_a_handle_nobody_mentioned_is_refused(
    worker: TaskWorker, triage: TeamAgent, research: TeamAgent, ana: Any
) -> None:
    refusal = _delegate(AgentDeps(user=ana, mentioned_agents=("research",)))

    assert refusal == ChildSessionRefusal("handle", "'triage' was not mentioned; only: research")
    assert _nothing_queued(worker)


def test_a_policy_that_refuses_the_delegation_queues_nothing(
    worker: TaskWorker, triage: TeamAgent, ana: Any
) -> None:
    CLOSED.add("triage")

    assert _delegate(AgentDeps(user=ana, mentioned_agents=("triage",))).refused == "can_delegate"
    assert _nothing_queued(worker)


@pytest.mark.parametrize("case", ["anonymous", "nobody", "unnamed", "someone-else"])
def test_a_run_that_does_not_act_for_its_own_signed_in_user_hands_nothing_on(
    worker: TaskWorker, triage: TeamAgent, ana: Any, sponsor: Any, case: str
) -> None:
    deps = {
        "anonymous": AgentDeps(user=AnonymousUser()),
        "nobody": AgentDeps(user=None),
        "unnamed": AgentDeps(user=ana, principal=sponsor),
        "someone-else": AgentDeps(user=ana, principal=sponsor, chain=(("user", str(sponsor.pk)),)),
    }[case]
    deps.mentioned_agents = ("triage",)

    assert _delegate(deps).refused == "principal"
    assert _nothing_queued(worker)


@pytest.mark.parametrize("bound", [None, frozenset({"delete", "delegate_to"})])
def test_work_a_child_hands_on_keeps_what_its_parent_gated_and_bound(
    worker: TaskWorker,
    runner: StoreRunner,
    triage: TeamAgent,
    ana: Any,
    bound: frozenset[str] | None,
) -> None:
    deleted: list[str] = []
    offered: list[list[str]] = []

    def delete() -> str:
        """Delete it."""
        deleted.append("it")
        return "deleted"

    def model(messages: Any, info: AgentInfo) -> ModelResponse:
        offered.append(sorted(tool.name for tool in info.function_tools))
        return ModelResponse([ToolCallPart("delete", {})])

    runner.mounts["support"] = (FunctionModel(model), [FunctionToolset([delete])])
    root = ThreadRef("root", "main")
    child = ChildLineage(root, root, 1, bound, frozenset({"delete"}))
    _delegate(AgentDeps(user=ana, mentioned_agents=("triage",)), capabilities=[child])
    item = TeamWork.objects.get()
    assert item.queue_run_id is not None
    worker.run(item.queue_run_id)

    item.refresh_from_db()
    kept = item.get_lineage()
    assert (kept.tools, kept.gated) == (None if bound is None else sorted(bound), ["delete"])
    assert (item.state, deleted) == ("waiting", [])
    assert offered == [["delete"] if bound else ["delete", "own_tool"]]


def test_a_named_agent_is_not_offered_in_an_impersonated_run(
    worker: TaskWorker, triage: TeamAgent, ana: Any, sponsor: Any
) -> None:
    seen: list[list[str]] = []

    def model(messages: Any, info: AgentInfo) -> ModelResponse:
        seen.append([tool.name for tool in info.function_tools])
        return ModelResponse([TextPart("ok")])

    agent = Agent(FunctionModel(model), toolsets=[DelegationToolset("main", work_items=TeamWork)])
    principal = Impersonating(sponsor, ana)
    deps = AgentDeps(user=sponsor, principal=principal, mentioned_agents=("triage",))
    async_to_sync(agent.run)("go", deps=deps)

    assert seen == [[]]
    with pytest.raises(ValueError, match="no chain"):
        act_as_named_agent(deps, TeamAgent, "triage")
    assert _nothing_queued(worker)
