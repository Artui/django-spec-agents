from __future__ import annotations

from typing import Any

import pytest
from asgiref.sync import async_to_sync
from django.contrib.auth.models import AnonymousUser
from pydantic_ai import Agent
from pydantic_ai.messages import ModelResponse, TextPart
from pydantic_ai.models.function import AgentInfo, FunctionModel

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
from tests.work_items.runner import in_chat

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
    assert receipt == ChildSessionReceipt("support", item.thread_id, None)
    assert item.chain == [["agent", "triage"], ["user", str(ana.pk)]]
    assert (item.task, item.source, item.parent) == ("Sort it.", "chat", ThreadRef("chat", "main"))
    lineage = item.get_lineage()
    assert (lineage.root, lineage.depth, lineage.tools) == (ThreadRef("chat", "main"), 1, None)
    assert item.parent_run_id is not None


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
