from __future__ import annotations

from typing import Any

import pytest
from asgiref.sync import async_to_sync
from django.contrib.auth import get_user_model
from django_service_specs import PrincipalResolvers, PrincipalUnavailable
from pydantic_ai.messages import ModelResponse, ToolCallPart
from pydantic_ai.models.function import FunctionModel
from pydantic_ai.toolsets import ApprovalRequiredToolset, FunctionToolset

from django_spec_agents.contrib.store.default_inbound_queue import DefaultInboundQueue
from django_spec_agents.persistence.types.thread_ref import ThreadRef
from django_spec_agents.policy.charter import charter_guard
from django_spec_agents.testing import tool_calling_model
from django_spec_agents.work_items import WorkRefusedError
from django_spec_agents.work_items.enqueue_work import enqueue_work
from tests.headless.task_worker import TaskWorker
from tests.named_agents.testapp.models import ASKED, Bot, TeamAgent, TeamWork
from tests.work_items.runner import StoreRunner, request_of
from tests.work_items.test_run_work_item import _refunds

pytestmark = pytest.mark.django_db(transaction=True)

HOME = ThreadRef("home", "main")


@pytest.fixture
def duty(triage: TeamAgent) -> TeamAgent:
    TeamAgent.objects.update(charter_tools=["refund"])
    return triage


def _run(worker: TaskWorker, item: TeamWork) -> TeamWork:
    assert item.queue_run_id is not None
    worker.run(item.queue_run_id)
    item.refresh_from_db()
    return item


def _reports(user: Any) -> list[str]:
    pending = async_to_sync(DefaultInboundQueue().pending)(HOME, request=request_of(user))
    return [message.body["outcome"] for message in pending]


def test_a_duty_runs_as_the_agent_alone_in_its_sponsors_thread(
    worker: TaskWorker, runner: StoreRunner, duty: TeamAgent, bot: Bot, sponsor: Any
) -> None:
    item = _run(worker, enqueue_work(TeamWork, "triage", "Tidy up.", [], parent=HOME))

    assert (item.state, item.reason) == ("done", "")
    assert (item.chain, item.requester_id) == ([["agent", "triage"]], str(sponsor.pk))
    [deps] = runner.seen
    assert (deps.user, deps.principal, deps.chain) == (None, bot, (("agent", "triage"),))
    assert _reports(sponsor) == ["ok"]
    assert ASKED == []


@pytest.mark.parametrize("may", [True, False])
def test_a_spec_in_a_duty_answers_for_the_agent_and_never_for_its_sponsor(
    worker: TaskWorker, runner: StoreRunner, duty: TeamAgent, bot: Bot, sponsor: Any, may: bool
) -> None:
    get_user_model().objects.filter(pk=sponsor.pk).update(username="ana")
    Bot.objects.update(may_refund=may)
    ran: list[Any] = []
    runner.mounts["support"] = (tool_calling_model("refund"), [_refunds(ran)])

    _run(worker, enqueue_work(TeamWork, "triage", "Tidy up.", []))

    assert ran == ([bot] if may else [])


@pytest.mark.parametrize("tools", [["refund"], ["other"]])
def test_a_duty_runs_only_the_tools_its_charter_names(
    worker: TaskWorker, runner: StoreRunner, duty: TeamAgent, tools: list[str]
) -> None:
    TeamAgent.objects.update(charter_tools=tools)
    Bot.objects.update(may_refund=True)
    ran: list[Any] = []
    runner.mounts["support"] = (tool_calling_model("refund"), [_refunds(ran)])

    _run(worker, enqueue_work(TeamWork, "triage", "Tidy up.", []))

    assert len(ran) == (1 if tools == ["refund"] else 0)


def test_a_runner_that_rebuilds_nothing_still_holds_a_duty_to_its_charter(
    worker: TaskWorker, runner: StoreRunner, duty: TeamAgent
) -> None:
    TeamAgent.objects.update(charter_tools=["other"])
    Bot.objects.update(may_refund=True)
    ran: list[Any] = []
    runner.mounts["support"] = (tool_calling_model("refund"), [_refunds(ran)])
    runner.composes = False

    _run(worker, enqueue_work(TeamWork, "triage", "Tidy up.", []))

    assert (ran, len(runner.seen)) == ([], 1)


def test_an_empty_charter_permits_no_duty(
    worker: TaskWorker, runner: StoreRunner, duty: TeamAgent, sponsor: Any
) -> None:
    item = enqueue_work(TeamWork, "triage", "Tidy up.", [], parent=HOME)
    TeamAgent.objects.update(charter_tools=[])

    with pytest.raises(WorkRefusedError) as refused:
        enqueue_work(TeamWork, "triage", "Tidy up.", [])
    assert refused.value.refused == "charter"
    assert TeamWork.objects.count() == 1

    assert _run(worker, item).state == "refused"
    assert "permits no tool" in item.reason
    assert runner.seen == []
    assert _reports(sponsor) == ["failed"]


def test_a_duty_whose_agent_changed_hands_is_refused(
    worker: TaskWorker, runner: StoreRunner, duty: TeamAgent
) -> None:
    item = enqueue_work(TeamWork, "triage", "Tidy up.", [])
    other = get_user_model().objects.create_user(username="o", email="o@example.com")
    TeamAgent.objects.update(sponsor=other)

    assert _run(worker, item).state == "refused"
    assert "another sponsor" in item.reason
    assert runner.seen == []


def _park(worker: TaskWorker, runner: StoreRunner) -> TeamWork:
    def refund() -> str:
        return "refunded"

    gated = ApprovalRequiredToolset(FunctionToolset([refund]))
    model = FunctionModel(lambda *_: ModelResponse([ToolCallPart("refund", {})]))
    runner.mounts["support"] = (model, [gated])
    return _run(worker, enqueue_work(TeamWork, "triage", "Tidy up.", []))


def test_a_gated_tool_in_a_duty_parks_and_only_the_sponsor_goes_on(
    worker: TaskWorker, runner: StoreRunner, duty: TeamAgent, bot: Bot, sponsor: Any, ana: Any
) -> None:
    item = _park(worker, runner)
    assert item.state == "waiting"

    async_to_sync(runner.run)("support", item.thread_id, sponsor)

    assert [(deps.user, deps.principal) for deps in runner.seen] == [(None, bot)] * 2
    assert (
        async_to_sync(runner.store("support").load)(item.thread_id, request=request_of(ana)) is None
    )


def test_a_parked_duty_whose_sponsor_was_replaced_is_not_the_old_ones_to_run(
    worker: TaskWorker, runner: StoreRunner, duty: TeamAgent, sponsor: Any, ana: Any
) -> None:
    item = _park(worker, runner)

    for heir in (ana, None):
        TeamAgent.objects.update(sponsor=heir)
        with pytest.raises(PrincipalUnavailable, match="Only the person"):
            async_to_sync(runner.run)("support", item.thread_id, sponsor)


def test_principals_that_know_no_charter_never_run_a_duty(
    worker: TaskWorker, runner: StoreRunner, duty: TeamAgent, sponsor: Any
) -> None:
    item = _park(worker, runner)
    runner.principals = PrincipalResolvers().extend(agent=lambda _: object())

    with pytest.raises(ValueError, match="named_agent_principals"):
        async_to_sync(runner.run)("support", item.thread_id, sponsor)


def test_a_duty_that_runs_away_disables_its_agent_and_the_next_is_refused(
    worker: TaskWorker, runner: StoreRunner, duty: TeamAgent
) -> None:
    TeamAgent.objects.update(charter_tools=["own_tool"])
    model = FunctionModel(lambda *_: ModelResponse([ToolCallPart("own_tool", {})]))
    runner.mounts["support"] = (model, [])

    item = enqueue_work(TeamWork, "triage", "Tidy up.", [])
    assert _run(worker, item).state == "failed"

    duty.refresh_from_db()
    assert not duty.enabled
    assert duty.paused_reason.startswith("Its own work was stopped: ")
    with pytest.raises(WorkRefusedError, match="is disabled"):
        enqueue_work(TeamWork, "triage", "Again.", [])


def test_one_key_queues_one_duty(worker: TaskWorker, duty: TeamAgent, sponsor: Any) -> None:
    first = enqueue_work(TeamWork, "triage", "Tidy up.", [], dedupe_key="daily")

    assert enqueue_work(TeamWork, "triage", "Tidy up.", [], dedupe_key="daily") == first
    with pytest.raises(WorkRefusedError, match="another chain"):
        enqueue_work(TeamWork, "triage", "x", [("user", sponsor.pk)], dedupe_key="daily")


def _never(*_: Any) -> ModelResponse:
    raise ValueError("secret dsn")


def test_a_duty_that_ends_on_an_unexpected_error_says_which_kind(
    worker: TaskWorker, runner: StoreRunner, duty: TeamAgent
) -> None:
    runner.mounts["support"] = (FunctionModel(_never), [])

    item = _run(worker, enqueue_work(TeamWork, "triage", "Tidy up.", []))

    assert item.state == "failed"
    assert "(ValueError)" in item.reason and "secret dsn" not in item.reason
    assert worker.rows[str(item.queue_run_id)].state == "FAILED"


def test_an_agent_that_failed_out_keeps_no_text_of_the_error(
    worker: TaskWorker, runner: StoreRunner, duty: TeamAgent
) -> None:
    TeamAgent.objects.update(charter_max_failures=1)
    runner.mounts["support"] = (FunctionModel(_never), [])

    _run(worker, enqueue_work(TeamWork, "triage", "Tidy up.", []))

    duty.refresh_from_db()
    reason = "Its own work failed too often in a row: ValueError"
    assert (duty.enabled, duty.paused_reason) == (False, reason)


def test_a_duty_without_its_extra_says_the_server_lacks_something(
    worker: TaskWorker, runner: StoreRunner, duty: TeamAgent, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(charter_guard, "find_spec", lambda _: None)

    item = _run(worker, enqueue_work(TeamWork, "triage", "Tidy up.", []))

    assert item.state == "failed"
    assert "a package or a setting may be missing" in item.reason
