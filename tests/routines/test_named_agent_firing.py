from __future__ import annotations

from collections.abc import Iterator, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from asgiref.sync import async_to_sync
from django.contrib.auth import get_user_model
from django.core.exceptions import ImproperlyConfigured
from django_service_specs import NotPermitted
from pydantic_ai.messages import ModelResponse, TextPart
from pydantic_ai.models.function import FunctionModel

from django_spec_agents.headless.types.firing_state import FiringState
from django_spec_agents.routines import (
    RoutineFiring,
    RoutineFiringRefusedError,
    RoutineSweep,
    SweepResult,
    authorize_firing,
    due_routines,
)
from django_spec_agents.routines.run_agent_spec import run_agent_spec
from django_spec_agents.testing import tool_calling_model
from tests.headless.task_worker import TaskWorker
from tests.named_agents.testapp.models import ASKED, CLOSED, Bot, TeamAgent
from tests.routines.firing import AgentRunner
from tests.routines.sweeping import routine
from tests.routines.testapp.models import OwnRoutinesPolicy, TeamRoutine
from tests.work_items.runner import StoreRunner, request_of
from tests.work_items.test_run_work_item import _refunds

pytestmark = pytest.mark.django_db(transaction=True)

FIRE = "run_routine"
DUE = datetime(2026, 11, 16, 8, tzinfo=UTC)
SAYS_DONE = FunctionModel(lambda *_: ModelResponse([TextPart("done")]))


@pytest.fixture
def runner(db: None) -> StoreRunner:
    return StoreRunner({"support": (SAYS_DONE, ())})


@pytest.fixture
def worker(runner: StoreRunner) -> Iterator[TaskWorker]:
    yield _worker(runner)
    ASKED.clear()
    CLOSED.clear()


@pytest.fixture
def chartered(triage: TeamAgent) -> TeamAgent:
    TeamAgent.objects.update(charter_tools=["refund"])
    return triage


def _worker(runner: Any) -> TaskWorker:
    return TaskWorker({FIRE: run_agent_spec(TeamRoutine, runner, timeout=30.0)}, lambda: DUE)


def _named(requester: Any, **changes: Any) -> TeamRoutine:
    return routine(requester, DUE, **{"agent_id": "support", "actor": "triage", **changes})


def _sweep(worker: TaskWorker) -> SweepResult:
    return due_routines(TeamRoutine, RoutineSweep(worker, FIRE), now=DUE)


def _fire(worker: TaskWorker, fired: TeamRoutine) -> None:
    assert _sweep(worker).fired == [fired.pk]
    fired.refresh_from_db()
    assert fired.last_run_id is not None
    worker.run(fired.last_run_id)


def test_a_routine_with_no_requester_fires_as_the_agent_alone_in_its_stewards_thread(
    worker: TaskWorker,
    runner: StoreRunner,
    chartered: TeamAgent,
    bot: Bot,
    steward: Any,
) -> None:
    fired = _named(None)

    _fire(worker, fired)

    [row] = worker.rows.values()
    assert (row.state, row.output["outcome"]) == ("SUCCEEDED", "completed")
    [deps] = runner.seen
    assert (deps.user, deps.principal, deps.chain) == (None, bot, (("agent", "triage"),))
    assert fired.last_thread_id is not None
    load = async_to_sync(runner.store("support").load)
    stored = load(fired.last_thread_id, request=request_of(steward))
    assert stored is not None and stored.lineage is not None
    assert stored.lineage.chain == [["agent", "triage"]]
    assert (stored.lineage.root.thread_id, stored.lineage.root.scope) == (
        fired.last_thread_id,
        "support",
    )
    assert ASKED == []


@pytest.mark.parametrize("composes", [True, False])
@pytest.mark.parametrize("tools", [["refund"], ["other"]])
def test_a_standing_duty_runs_only_the_tools_its_charter_names(
    worker: TaskWorker, runner: StoreRunner, chartered: TeamAgent, tools: list[str], composes: bool
) -> None:
    TeamAgent.objects.update(charter_tools=tools)
    Bot.objects.update(may_refund=True)
    ran: list[Any] = []
    runner.mounts["support"] = (tool_calling_model("refund"), [_refunds(ran)])
    runner.composes = composes

    _fire(worker, _named(None))

    assert len(ran) == (1 if tools == ["refund"] else 0)


def test_a_routine_with_a_requester_fires_as_the_chain_of_both(
    worker: TaskWorker,
    runner: StoreRunner,
    triage: TeamAgent,
    bot: Bot,
    ana: Any,
) -> None:
    _fire(worker, _named(ana))

    [deps] = runner.seen
    assert deps.user == ana
    assert deps.principal.chain == (bot, ana)
    assert deps.chain == (("agent", "triage"), ("user", str(ana.pk)))
    assert set(ASKED) == {((ana,), "triage")}


@pytest.mark.parametrize(("person", "agent"), [(True, True), (True, False), (False, True)])
def test_a_spec_in_a_firing_needs_the_right_of_every_link(
    worker: TaskWorker,
    runner: StoreRunner,
    triage: TeamAgent,
    ana: Any,
    steward: Any,
    person: bool,
    agent: bool,
) -> None:
    Bot.objects.update(may_refund=agent)
    ran: list[Any] = []
    runner.mounts["support"] = (tool_calling_model("refund"), [_refunds(ran)])
    runner.quiet = True

    _fire(worker, _named(ana if person else steward))

    assert len(ran) == (1 if person and agent else 0)


REFUSALS: list[tuple[str, dict[str, Any], str]] = [
    ("missing", {"handle": "gone"}, "No named agent has the handle"),
    ("disabled", {"enabled": False}, "is disabled"),
    ("orphan", {"steward": None}, "has no steward"),
    ("nobody", {"identity_key": "nobody"}, "has no identity"),
    ("reconfigured", {"agent_id": "research"}, "does not run 'support'"),
]


@pytest.mark.parametrize("duty", [True, False])
@pytest.mark.parametrize(("changes", "reason"), [r[1:] for r in REFUSALS], ids=lambda _: "")
def test_a_routine_whose_agent_may_not_act_is_paused_and_never_fires_as_a_person(
    worker: TaskWorker,
    chartered: TeamAgent,
    ana: Any,
    duty: bool,
    changes: dict[str, Any],
    reason: str,
) -> None:
    TeamAgent.objects.filter(pk=chartered.pk).update(**changes)
    refused = _named(None if duty else ana)

    assert _sweep(worker).paused == [refused.pk]

    refused.refresh_from_db()
    assert (refused.enabled, worker.rows) == (False, {})
    assert reason in refused.paused_reason


def test_a_standing_duty_with_an_empty_charter_is_paused(
    worker: TaskWorker,
    triage: TeamAgent,
) -> None:
    refused = _named(None)

    assert _sweep(worker).paused == [refused.pk]

    refused.refresh_from_db()
    assert refused.paused_reason == "The charter of 'triage' permits no tool."


def test_an_agent_that_takes_no_work_from_the_requester_pauses_the_routine(
    worker: TaskWorker,
    triage: TeamAgent,
    ana: Any,
) -> None:
    CLOSED.add("triage")
    refused = _named(ana)

    assert _sweep(worker).paused == [refused.pk]

    refused.refresh_from_db()
    assert refused.paused_reason == "'triage' takes no work from its requester."


def test_a_requester_who_may_not_act_stops_the_agent_too(
    worker: TaskWorker,
    chartered: TeamAgent,
    ana: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(OwnRoutinesPolicy, "can_run", lambda self, chain, routine: True)
    get_user_model().objects.filter(pk=ana.pk).update(is_active=False)
    refused = _named(ana)

    assert _sweep(worker).paused == [refused.pk]
    assert worker.rows == {}


def test_a_routine_that_names_no_one_is_paused(worker: TaskWorker) -> None:
    refused = _named(None, actor="")

    assert _sweep(worker).paused == [refused.pk]

    refused.refresh_from_db()
    assert refused.paused_reason == "It names neither an actor nor a requester."


def test_a_firing_whose_routine_lost_every_link_runs_as_no_one(
    runner: StoreRunner,
    steward: Any,
) -> None:
    emptied = _named(None, actor="")
    service = run_agent_spec(TeamRoutine, runner, timeout=5.0).service

    with pytest.raises(RoutineFiringRefusedError, match="neither"):
        async_to_sync(service)(steward, RoutineFiring(emptied.pk, "t"))
    assert runner.seen == []


@pytest.mark.parametrize("duty", [True, False])
def test_the_policy_is_asked_about_every_principal_of_the_chain(
    worker: TaskWorker,
    chartered: TeamAgent,
    bot: Bot,
    ana: Any,
    monkeypatch: pytest.MonkeyPatch,
    duty: bool,
) -> None:
    asked: list[Sequence[Any]] = []
    monkeypatch.setattr(OwnRoutinesPolicy, "can_run", lambda self, chain, _: asked.append(chain))
    refused = _named(None if duty else ana)

    assert _sweep(worker).paused == [refused.pk]

    refused.refresh_from_db()
    assert refused.paused_reason == "Its principal may no longer run it."
    assert asked == [(bot,) if duty else (bot, ana)]


@pytest.mark.parametrize("duty", [True, False])
def test_an_agent_disabled_before_the_worker_lapses_the_firing(
    worker: TaskWorker,
    runner: StoreRunner,
    chartered: TeamAgent,
    ana: Any,
    duty: bool,
) -> None:
    fired = _named(None if duty else ana)
    _sweep(worker)
    TeamAgent.objects.update(enabled=False)

    worker.run("1")

    assert worker.state("1") is FiringState.LAPSED
    assert runner.seen == []
    _sweep(worker)
    fired.refresh_from_db()
    later = due_routines(TeamRoutine, RoutineSweep(worker, FIRE), now=DUE + timedelta(days=1))
    assert later.paused == [fired.pk]


def test_a_duty_whose_agent_changed_hands_lapses(
    worker: TaskWorker,
    runner: StoreRunner,
    chartered: TeamAgent,
) -> None:
    _named(None)
    _sweep(worker)
    heir = get_user_model().objects.create_user(username="heir", email="h@example.com")
    TeamAgent.objects.update(steward=heir)

    worker.run("1")

    assert worker.state("1") is FiringState.LAPSED
    assert runner.seen == []


def test_only_the_steward_may_enqueue_a_standing_duty(
    worker: TaskWorker,
    chartered: TeamAgent,
    ana: Any,
) -> None:
    params = {"routine_id": _named(None).pk, "thread_id": "t"}

    with pytest.raises(NotPermitted):
        worker.enqueue(FIRE, params, actor=ana)


@pytest.mark.parametrize("duty", [True, False])
def test_a_runner_that_forgets_the_chain_is_refused(
    worker: TaskWorker,
    runner: StoreRunner,
    chartered: TeamAgent,
    ana: Any,
    duty: bool,
) -> None:
    ran: list[Any] = []
    runner.mounts["support"] = (tool_calling_model("refund"), [_refunds(ran)])
    runner.acts, runner.composes = False, False

    _fire(worker, _named(None if duty else ana))

    assert (worker.rows["1"].state, ran) == ("FAILED", [])


def test_a_routine_with_no_actor_asks_no_agent_and_hands_the_runner_no_chain(ana: Any) -> None:
    runner = AgentRunner(model=SAYS_DONE)
    worker = _worker(runner)

    _fire(worker, routine(ana, DUE, agent_id="support"))

    [call] = runner.calls
    assert (call.principal, call.lineage, len(call.capabilities)) == (ana, None, 2)
    assert ASKED == []


def test_an_actor_on_a_model_with_no_named_agents_is_a_failure_and_not_a_firing(
    worker: TaskWorker,
    ana: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delattr(TeamRoutine, "named_agent_model")
    broken = _named(ana)

    assert _sweep(worker).failed == [broken.pk]
    assert worker.rows == {}
    with pytest.raises(ImproperlyConfigured, match="no named_agent_model"):
        authorize_firing(OwnRoutinesPolicy(), broken)
    assert _named(None).thread_owner() is None


def test_a_parked_duty_is_asked_about_as_its_stewards_thread(
    worker: TaskWorker,
    chartered: TeamAgent,
    steward: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked: list[Any] = []

    def thread_waits(cls: Any, thread_id: str, principal: Any) -> bool:
        asked.append((thread_id, principal))
        return True

    monkeypatch.setattr(TeamRoutine, "thread_waits", classmethod(thread_waits))
    parked = _named(None, last_thread_id="t-1")

    assert _sweep(worker).busy == [parked.pk]
    assert asked == [("t-1", steward)]

    TeamAgent.objects.update(steward=None)
    TeamRoutine.objects.update(next_fire_at=DUE)
    assert _sweep(worker).paused == [parked.pk]
    assert len(asked) == 1


def test_deleting_the_requester_leaves_no_standing_duty_behind(
    chartered: TeamAgent,
    ana: Any,
) -> None:
    _named(ana)

    ana.delete()

    assert not TeamRoutine.objects.exists()


@pytest.mark.parametrize("duty", [True, False], ids=["a-duty", "for-a-person"])
def test_a_routine_sends_its_agents_instructions_after_the_hosts(
    worker: TaskWorker, runner: StoreRunner, chartered: TeamAgent, ana: Any, duty: bool
) -> None:
    TeamAgent.objects.update(instructions="Rule of triage.")
    sent: list[Any] = []

    def respond(_: Any, info: Any) -> ModelResponse:
        sent.append(info.instructions)
        return ModelResponse([TextPart("done")])

    runner.instructions = lambda: "Host rule."
    runner.mounts["support"] = (FunctionModel(respond), ())

    _fire(worker, _named(None if duty else ana))
    _fire(worker, _named(ana, actor=""))

    intro = chartered.instructions_intro()
    assert sent == [f"Host rule.\n\n{intro}\n\nRule of triage.", "Host rule."]
