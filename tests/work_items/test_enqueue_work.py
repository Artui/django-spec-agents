from __future__ import annotations

from decimal import Decimal
from typing import Any

import pytest

from django_spec_agents.persistence.types.thread_ref import ThreadRef
from django_spec_agents.work_items import WorkQueue, WorkRefusedError, WorkSource, WorkState
from django_spec_agents.work_items.enqueue_work import enqueue_work
from tests.headless.task_worker import TaskWorker
from tests.named_agents.testapp.models import ASKED, CLOSED, QUEUES, Bot, TeamAgent, TeamWork
from tests.work_items.runner import StoreRunner

pytestmark = pytest.mark.django_db(transaction=True)


def _refused(worker: TaskWorker, *args: Any, **kwargs: Any) -> str:
    with pytest.raises(WorkRefusedError) as error:
        enqueue_work(TeamWork, *args, **kwargs)
    assert (worker.rows, TeamWork.objects.count()) == ({}, 0)
    assert str(error.value) == error.value.reason
    return error.value.refused


def test_the_agent_goes_in_front_of_the_person_and_the_item_is_queued_as_them(
    worker: TaskWorker, triage: TeamAgent, ana: Any
) -> None:
    item = enqueue_work(TeamWork, "triage", "Sort the inbox.", [("user", ana.pk)])

    kept = TeamWork.objects.get()
    assert kept.chain == [["agent", "triage"], ["user", str(ana.pk)]]
    assert (kept.agent, kept.agent_id, kept.task) == ("triage", "support", "Sort the inbox.")
    assert (kept.source, kept.state, kept.requester_id) == ("host", "queued", str(ana.pk))
    assert (kept.parent, kept.budget, kept.dedupe_key) == (None, None, None)
    [(run_id, row)] = worker.rows.items()
    assert (row.spec_name, row.params) == ("work", {"work_item_id": str(item.pk)})
    assert (row.actor_pk, kept.queue_run_id) == (str(ana.pk), run_id)
    lineage = kept.get_lineage()
    assert lineage.root == kept.thread == ThreadRef(kept.thread_id, "support")
    assert (lineage.depth, lineage.tools, lineage.chain) == (0, None, kept.chain)


def test_what_the_host_says_of_the_item_is_kept(
    worker: TaskWorker, triage: TeamAgent, ana: Any
) -> None:
    parent = ThreadRef("chat", "main")
    enqueue_work(
        TeamWork,
        "triage",
        "x",
        [("user", ana.pk)],
        source=WorkSource.ROUTINE,
        parent=parent,
        budget=Decimal("1.5"),
    )

    kept = TeamWork.objects.get()
    assert (kept.source, kept.parent, kept.budget) == ("routine", parent, Decimal("1.5"))
    assert (kept.get_lineage().root, kept.get_lineage().depth) == (parent, 1)


@pytest.mark.parametrize("behind", [[], [("agent", "research")], [("user", 1), ("agent", "bot")]])
def test_a_chain_with_no_person_at_its_end_is_refused_at_enqueue(
    worker: TaskWorker, triage: TeamAgent, research: TeamAgent, behind: list[Any]
) -> None:
    assert _refused(worker, "triage", "x", behind) == "chain"


@pytest.mark.parametrize(("cap", "queued"), [(3, True), (2, False)])
def test_enqueued_work_past_the_cap_is_refused_counting_agents_only(
    worker: TaskWorker, triage: TeamAgent, research: TeamAgent, ana: Any, cap: int, queued: bool
) -> None:
    QUEUES["team"] = WorkQueue(worker, "work", max_chain_length=cap)
    behind = [("agent", "research"), ("agent", "triage"), ("user", ana.pk)]

    if queued:
        assert len(enqueue_work(TeamWork, "triage", "x", behind).chain) == 4
    else:
        assert _refused(worker, "triage", "x", behind) == "max_chain_length"


def test_the_cap_is_four_agents_and_never_none() -> None:
    assert WorkQueue(None, "work").max_chain_length == 4  # ty: ignore[invalid-argument-type]
    with pytest.raises(ValueError, match="at least 1"):
        WorkQueue(None, "work", max_chain_length=0)  # ty: ignore[invalid-argument-type]


def test_an_agent_or_a_person_who_may_not_act_is_refused(
    worker: TaskWorker, triage: TeamAgent, ana: Any
) -> None:
    person = [("user", ana.pk)]

    assert _refused(worker, "absent", "x", person) == "principal"
    TeamAgent.objects.update(enabled=False)
    assert _refused(worker, "triage", "x", person) == "principal"
    TeamAgent.objects.update(enabled=True)
    type(ana).objects.filter(pk=ana.pk).update(is_active=False)
    assert _refused(worker, "triage", "x", person) == "principal"


def test_a_policy_that_refuses_the_chain_is_asked_about_those_behind_the_agent(
    worker: TaskWorker, triage: TeamAgent, research: TeamAgent, ana: Any
) -> None:
    CLOSED.add("research")

    behind = [("agent", "triage"), ("user", ana.pk)]
    assert _refused(worker, "research", "x", behind) == "can_delegate"
    assert [((Bot.objects.get(key="triage-bot"), ana), "research")] == ASKED


def test_an_agent_of_another_configuration_is_refused_only_when_one_is_asked_for(
    worker: TaskWorker, triage: TeamAgent, ana: Any
) -> None:
    person = [("user", ana.pk)]

    assert _refused(worker, "triage", "x", person, agent_id="research") == "agent"
    assert enqueue_work(TeamWork, "triage", "x", person, agent_id="support").agent_id == "support"


def test_a_dedupe_key_queues_once_per_agent_and_person(
    worker: TaskWorker, triage: TeamAgent, ana: Any, sponsor: Any
) -> None:
    first = enqueue_work(TeamWork, "triage", "x", [("user", ana.pk)], dedupe_key="order-1")
    again = enqueue_work(TeamWork, "triage", "y", [("user", ana.pk)], dedupe_key="order-1")
    other = enqueue_work(TeamWork, "triage", "x", [("user", sponsor.pk)], dedupe_key="order-1")

    assert (again.pk, again.task) == (first.pk, "x")
    assert other.pk != first.pk
    assert len(worker.rows) == 2


def test_a_queue_that_refuses_the_call_leaves_no_item(
    worker: TaskWorker, runner: StoreRunner, triage: TeamAgent, ana: Any
) -> None:
    worker.specs = {}

    with pytest.raises(KeyError):
        enqueue_work(TeamWork, "triage", "x", [("user", ana.pk)])

    assert not TeamWork.objects.exists()
    assert WorkState.QUEUED == "queued"


def test_a_dedupe_key_another_chain_used_is_refused_and_not_answered_with_its_item(
    worker: TaskWorker, triage: TeamAgent, research: TeamAgent, ana: Any
) -> None:
    person = [("user", ana.pk)]
    enqueue_work(TeamWork, "triage", "x", person, dedupe_key="order-1")

    with pytest.raises(WorkRefusedError) as error:
        enqueue_work(
            TeamWork, "triage", "x", [("agent", "research"), *person], dedupe_key="order-1"
        )

    assert error.value.refused == "dedupe_key"
    assert (len(worker.rows), TeamWork.objects.count()) == (1, 1)


def test_a_link_of_a_kind_nobody_registered_is_refused_at_enqueue(
    worker: TaskWorker, triage: TeamAgent, ana: Any
) -> None:
    assert _refused(worker, "triage", "x", [("robot", "r2"), ("user", ana.pk)]) == "principal"
