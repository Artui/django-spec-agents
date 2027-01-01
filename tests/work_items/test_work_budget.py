from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from decimal import Decimal
from typing import Any

import pytest
from asgiref.sync import async_to_sync
from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart, ToolCallPart
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.toolsets import ApprovalRequiredToolset, FunctionToolset
from pydantic_ai.usage import RequestUsage
from pydantic_ai_harness.spend_limits import SpendLimitExceeded

from django_spec_agents.contrib.store.default_spend_store import DefaultSpendStore
from django_spec_agents.contrib.store.models import StoredConversation
from django_spec_agents.persistence.types.child_lineage_record import ChildLineageRecord
from django_spec_agents.persistence.types.thread_ref import ThreadRef
from django_spec_agents.work_items.delegation_toolset import DelegationToolset
from django_spec_agents.work_items.enqueue_work import enqueue_work
from tests.headless.task_worker import TaskWorker
from tests.named_agents.testapp.models import QUEUES, STORES, TeamAgent, TeamWork
from tests.work_items.runner import StoreRunner
from tests.work_items.test_run_work_item import CHAT, _reports, _run

pytestmark = pytest.mark.django_db(transaction=True)

SPENT = "This work spent its budget. Part of it may have been done."


@pytest.fixture(autouse=True)
def store() -> Iterator[DefaultSpendStore]:
    STORES["team"] = DefaultSpendStore()
    yield STORES["team"]
    STORES.clear()


@pytest.fixture
def enforced(worker: TaskWorker) -> TaskWorker:
    QUEUES["team"] = replace(QUEUES["team"], enforce_budget=True)
    return worker


def _costly(*parts: Any) -> ModelResponse:
    """A response that costs two dollars and a half."""
    return ModelResponse(
        parts=list(parts), usage=RequestUsage(input_tokens=1_000_000), model_name="gpt-4o"
    )


def look() -> str:
    """Look around."""
    return "nothing"


def _looks(times: int) -> FunctionModel:
    """A model whose run makes ``times`` calls, then answers: a request more than that."""

    def respond(messages: list[ModelMessage], _: AgentInfo) -> ModelResponse:
        asked = sum(isinstance(message, ModelResponse) for message in messages)
        return _costly(TextPart("done") if asked >= times else ToolCallPart("look", {}))

    return FunctionModel(respond, model_name="gpt-4o")


def _queue(ana: Any, budget: str | None) -> TeamWork:
    amount = None if budget is None else Decimal(budget)
    return enqueue_work(TeamWork, "triage", "Go.", [("user", ana.pk)], parent=CHAT, budget=amount)


def _mount(runner: StoreRunner, times: int, *, gated: bool = False) -> None:
    tools: Any = FunctionToolset([look])
    runner.mounts["support"] = (_looks(times), [ApprovalRequiredToolset(tools) if gated else tools])


def _spent(store: DefaultSpendStore, item: TeamWork) -> Decimal:
    key = f"work_item|total|{item.thread_id}|total"
    return async_to_sync(store.get_many)([key])[key].usd


def test_by_default_an_item_with_a_budget_is_not_held_to_it(
    worker: TaskWorker,
    runner: StoreRunner,
    triage: TeamAgent,
    ana: Any,
    store: DefaultSpendStore,
) -> None:
    _mount(runner, 2)

    item = _run(worker, _queue(ana, "0.01"))

    assert (item.state, item.reason, item.budget) == ("done", "", Decimal("0.01"))
    assert "budget" not in StoredConversation.objects.get(thread_id=item.thread_id).lineage
    assert _spent(store, item) == 0


@pytest.mark.parametrize("on", [False, True], ids=["off", "on"])
def test_a_budget_in_the_lineage_an_item_is_queued_with_is_not_its_own(
    worker: TaskWorker, runner: StoreRunner, triage: TeamAgent, ana: Any, on: bool
) -> None:
    QUEUES["team"] = replace(QUEUES["team"], enforce_budget=on)
    _mount(runner, 2)
    lineage = ChildLineageRecord(ThreadRef("elsewhere"), 1, None, budget="0.01")

    item = _run(
        worker, enqueue_work(TeamWork, "triage", "Go.", [("user", ana.pk)], lineage=lineage)
    )

    assert (item.state, item.reason) == ("done", "")
    assert "budget" not in StoredConversation.objects.get(thread_id=item.thread_id).lineage


@pytest.mark.parametrize("quiet", [False, True], ids=["it-raises", "it-returns-failed"])
def test_a_run_over_its_budget_fails_with_the_reason_and_the_parent_is_told(
    enforced: TaskWorker, runner: StoreRunner, triage: TeamAgent, ana: Any, quiet: bool
) -> None:
    _mount(runner, 2)
    runner.quiet = quiet

    item = _run(enforced, _queue(ana, "4"))

    assert (item.state, item.reason) == ("failed", SPENT)
    [(outcome, told)] = _reports(ana)
    assert outcome == "budget"
    assert "Budget 'work_item' exhausted" in told


@pytest.mark.parametrize(
    ("budget", "charter", "state", "reason"),
    [
        (None, None, "done", ""),
        ("100", None, "done", ""),
        ("4", "100", "failed", SPENT),
        ("100", "4", "failed", "This work ended on an error (SpendLimitExceeded)."),
        (None, "4", "failed", "This work ended on an error (SpendLimitExceeded)."),
    ],
    ids=["neither", "budget-to-spare", "budget-lower", "charter-lower", "charter-alone"],
)
def test_the_lower_of_the_budget_and_the_charter_holds(
    enforced: TaskWorker,
    runner: StoreRunner,
    triage: TeamAgent,
    ana: Any,
    budget: str | None,
    charter: str | None,
    state: str,
    reason: str,
) -> None:
    TeamAgent.objects.update(charter_run_usd=charter)
    _mount(runner, 2)

    item = _run(enforced, _queue(ana, budget))

    assert item.state == state
    assert item.reason.startswith(reason)
    assert bool(item.reason) == bool(reason)


def test_a_run_after_an_approval_spends_from_what_the_first_run_left(
    enforced: TaskWorker,
    runner: StoreRunner,
    triage: TeamAgent,
    ana: Any,
    store: DefaultSpendStore,
) -> None:
    _mount(runner, 2, gated=True)
    item = _run(enforced, _queue(ana, "4"))
    assert (item.state, _spent(store, item)) == ("waiting", Decimal("2.5"))

    async_to_sync(runner.approve)("support", item.thread_id, ana)
    assert _spent(store, item) == 5
    with pytest.raises(SpendLimitExceeded, match=r"spent \$5\S* of \$4"):
        async_to_sync(runner.approve)("support", item.thread_id, ana)

    assert [outcome for outcome, _ in _reports(ana)] == ["budget"]
    assert _spent(store, item) == 5


def test_the_charter_still_bounds_each_run_after_an_approval_on_its_own(
    enforced: TaskWorker, runner: StoreRunner, triage: TeamAgent, ana: Any
) -> None:
    TeamAgent.objects.update(charter_run_usd="4")
    _mount(runner, 2, gated=True)
    item = _run(enforced, _queue(ana, "100"))

    async_to_sync(runner.approve)("support", item.thread_id, ana)
    stop = async_to_sync(runner.approve)("support", item.thread_id, ana)

    assert stop.outcome == "completed"


def test_what_the_person_types_later_spends_from_the_budget_too(
    enforced: TaskWorker, runner: StoreRunner, triage: TeamAgent, ana: Any
) -> None:
    _mount(runner, 0)
    item = _run(enforced, _queue(ana, "2"))
    assert item.state == "done"

    with pytest.raises(SpendLimitExceeded, match="Budget 'work_item' exhausted"):
        async_to_sync(runner.run)("support", item.thread_id, ana)

    item.refresh_from_db()
    assert (item.state, item.reason) == ("done", "")


def test_two_items_of_one_agent_do_not_share_a_budget(
    enforced: TaskWorker, runner: StoreRunner, triage: TeamAgent, ana: Any
) -> None:
    _mount(runner, 0)

    assert [_run(enforced, _queue(ana, "2")).state for _ in range(2)] == ["done", "done"]


def test_an_item_queued_before_the_setting_was_on_is_held_to_its_budget(
    worker: TaskWorker, runner: StoreRunner, triage: TeamAgent, ana: Any
) -> None:
    _mount(runner, 2)
    item = _queue(ana, "4")
    QUEUES["team"] = replace(QUEUES["team"], enforce_budget=True)

    assert _run(worker, item).state == "failed"


def test_a_thread_keeps_the_budget_its_first_run_began_with(
    enforced: TaskWorker, runner: StoreRunner, triage: TeamAgent, ana: Any
) -> None:
    _mount(runner, 0)
    item = _run(enforced, _queue(ana, "2"))
    TeamWork.objects.update(budget=100)
    QUEUES["team"] = replace(QUEUES["team"], enforce_budget=False)

    with pytest.raises(SpendLimitExceeded, match=r"of \$2"):
        async_to_sync(runner.run)("support", item.thread_id, ana)


@pytest.mark.parametrize("budget", ["0", "-1"])
def test_a_budget_that_allows_nothing_refuses_the_item(
    enforced: TaskWorker, runner: StoreRunner, triage: TeamAgent, ana: Any, budget: str
) -> None:
    item = _run(enforced, _queue(ana, budget))

    assert (item.state, item.reason) == ("refused", "This work's budget allows no spending.")
    assert runner.seen == []
    assert _reports(ana) == [("failed", item.reason)]


def test_work_handed_on_does_not_draw_on_its_parents_budget(
    enforced: TaskWorker,
    runner: StoreRunner,
    triage: TeamAgent,
    research: TeamAgent,
    ana: Any,
    store: DefaultSpendStore,
) -> None:
    def hands_on(messages: list[ModelMessage], _: AgentInfo) -> ModelResponse:
        call = ToolCallPart("delegate_to", {"handle": "research", "task": "Dig."})
        return _costly(call if len(messages) == 1 else TextPart("done"))

    runner.mounts["support"] = (
        FunctionModel(hands_on, model_name="gpt-4o"),
        [DelegationToolset("support", work_items=TeamWork)],
    )
    runner.mounts["research"] = (_looks(2), [FunctionToolset([look])])
    runner.mentioned = ("research",)
    parent = _run(enforced, _queue(ana, "6"))
    child = TeamWork.objects.get(agent="research")

    assert (child.budget, _run(enforced, child).state) == (None, "done")
    assert "budget" not in StoredConversation.objects.get(thread_id=child.thread_id).lineage
    assert (parent.state, _spent(store, parent)) == ("done", 5)


def test_a_duty_over_its_budget_counts_as_failed_and_leaves_its_agent_enabled(
    enforced: TaskWorker, runner: StoreRunner, triage: TeamAgent, steward: Any
) -> None:
    TeamAgent.objects.update(charter_tools=["look"])
    _mount(runner, 2)
    item = enqueue_work(TeamWork, "triage", "Tidy up.", [], budget=Decimal("4"))

    assert _run(enforced, item).reason == SPENT
    triage.refresh_from_db()
    assert (triage.enabled, triage.charter_failures) == (True, 1)

    with pytest.raises(SpendLimitExceeded):
        async_to_sync(runner.run)("support", item.thread_id, steward)
    triage.refresh_from_db()
    assert (triage.enabled, triage.charter_failures) == (True, 1)
