from __future__ import annotations

from collections.abc import Iterable
from typing import Any
from unittest import mock

import pytest
from asgiref.sync import sync_to_async
from django.contrib.auth.models import AnonymousUser
from django.http import HttpRequest

from django_spec_agents.policy.guard.tool_guard import ToolGuard
from django_spec_agents.routines import (
    RoutinePolicy,
    RoutineWriteRefusedError,
    list_routines,
    may_write_routine,
    pause_routine,
    update_routine,
)
from tests.named_agents.testapp.models import TeamAgent
from tests.routines.conftest import draft, request_as
from tests.routines.sweeping import routine
from tests.routines.test_authoring_toolset import _approve, _call, _card, _update_args
from tests.routines.testapp.models import OwnRoutinesPolicy, TeamRoutine
from tests.work_items.runner import named


class ShowsAllAdmitsNoRequester(RoutinePolicy[TeamRoutine]):
    """Written before standing duties, as a host may have: it shows the team, and `None` passes."""

    def visible(self, request: HttpRequest) -> Iterable[TeamRoutine]:
        return TeamRoutine.objects.order_by("pk")

    def can_write(self, request: HttpRequest, routine: TeamRoutine) -> bool:
        return routine.requester_id in (None, request.user.pk)

    def new_routine(self, request: HttpRequest) -> TeamRoutine:
        return TeamRoutine(team="core")


class NotDecided(ShowsAllAdmitsNoRequester):
    decides_standing_duties = False


class Stubbed(ShowsAllAdmitsNoRequester):
    decides_standing_duties = mock.Mock()


class StaffDecide(ShowsAllAdmitsNoRequester):
    """The host's own rule: staff see every duty and edit those of the core team."""

    decides_standing_duties = True

    def visible(self, request: HttpRequest) -> Iterable[TeamRoutine]:
        shown = TeamRoutine.objects.order_by("pk")
        return shown if request.user.is_staff else shown.filter(requester=request.user)

    def can_write(self, request: HttpRequest, routine: TeamRoutine) -> bool:
        return request.user.is_staff and routine.team == "core"


SILENT = [OwnRoutinesPolicy, ShowsAllAdmitsNoRequester, NotDecided, Stubbed]


def _duty(**changes: Any) -> TeamRoutine:
    requester = changes.pop("requester", None)
    return routine(requester, None, **{"agent_id": "support", "actor": "triage", **changes})


@pytest.mark.parametrize("policy", SILENT)
def test_a_silent_policy_leaves_a_standing_duty_to_its_agents_sponsor_alone(
    triage: TeamAgent,
    sponsor: Any,
    ana: Any,
    staff: Any,
    guard: ToolGuard,
    policy: Any,
) -> None:
    named("research", ana)
    duty, own = _duty(enabled=False), routine(sponsor, None)

    assert list_routines(policy(), request_as(sponsor)) == [own, duty]
    asked = request_as(sponsor)
    update_routine(
        policy(), asked, duty, draft(agent_id="support", name="Mine"), guard=guard, tool_defs=[]
    )
    pause_routine(policy(), asked, duty)
    duty.refresh_from_db()
    assert (duty.name, duty.enabled, duty.requester, duty.actor) == ("Mine", False, None, "triage")

    for stranger in (ana, staff):
        asked = request_as(stranger)
        assert list_routines(policy(), asked) == []
        with pytest.raises(RoutineWriteRefusedError):
            pause_routine(policy(), asked, duty)
        with pytest.raises(RoutineWriteRefusedError):
            update_routine(policy(), asked, duty, draft(), guard=guard, tool_defs=[])


def test_a_policy_that_decides_is_asked_and_the_sponsor_has_no_say(
    triage: TeamAgent,
    sponsor: Any,
    staff: Any,
    ana: Any,
) -> None:
    duty, elsewhere = _duty(), _duty(team="other")
    routine(ana, None)
    own = routine(staff, None)

    assert list_routines(StaffDecide(), request_as(staff)) == [own, duty, elsewhere]
    pause_routine(StaffDecide(), request_as(staff), duty)
    with pytest.raises(RoutineWriteRefusedError):
        pause_routine(StaffDecide(), request_as(staff), elsewhere)

    assert list_routines(StaffDecide(), request_as(sponsor)) == []
    with pytest.raises(RoutineWriteRefusedError):
        pause_routine(StaffDecide(), request_as(sponsor), duty)


@pytest.mark.parametrize("policy", [OwnRoutinesPolicy, StaffDecide])
def test_a_routine_with_a_requester_and_an_actor_is_the_policys_and_not_the_sponsors(
    triage: TeamAgent,
    sponsor: Any,
    ana: Any,
    staff: Any,
    policy: Any,
) -> None:
    both = _duty(requester=ana)

    assert list_routines(policy(), request_as(ana)) == [both]
    assert list_routines(policy(), request_as(sponsor)) == []
    assert not may_write_routine(policy(), request_as(sponsor), both)
    assert may_write_routine(policy(), request_as(staff), both)


def test_a_sponsor_who_may_no_longer_answer_sees_no_duty(
    triage: TeamAgent,
    sponsor: Any,
) -> None:
    duty = _duty()
    type(sponsor).objects.filter(pk=sponsor.pk).update(email="")

    assert list_routines(OwnRoutinesPolicy(), request_as(sponsor)) == []
    assert not may_write_routine(OwnRoutinesPolicy(), request_as(sponsor), duty)


@pytest.mark.parametrize("caller", [None, AnonymousUser()])
def test_an_agent_with_no_sponsor_has_not_an_anonymous_one(
    triage: TeamAgent,
    caller: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("django_spec_agents.routines.utils.sponsor_answers", lambda agent: True)
    TeamAgent.objects.update(sponsor=None)

    assert not may_write_routine(OwnRoutinesPolicy(), request_as(caller), _duty())


def test_a_model_with_no_named_agents_shows_no_duty(
    triage: TeamAgent,
    sponsor: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delattr(TeamRoutine, "named_agent_model")
    duty = _duty()

    assert list_routines(ShowsAllAdmitsNoRequester(), request_as(sponsor)) == []
    assert not may_write_routine(ShowsAllAdmitsNoRequester(), request_as(sponsor), duty)


@pytest.mark.django_db(transaction=True)
async def test_the_toolset_shows_the_sponsor_a_duty_and_its_card_names_the_agent(
    triage: TeamAgent,
    sponsor: Any,
    ana: Any,
) -> None:
    await TeamAgent.objects.aupdate(agent_id="assistant")
    duty = await sync_to_async(_duty)(agent_id="assistant")

    listed = await _call(sponsor, "list_routines", {})
    [part] = [p for m in listed.all_messages() for p in m.parts if p.part_kind == "tool-return"]
    assert [(r["id"], r["actor"], r["standing_duty"]) for r in part.content] == [
        (str(duty.pk), "triage", True)
    ]

    waiting = await _call(sponsor, "update_routine", _update_args(duty.pk))
    assert _card(waiting).splitlines()[0] == (
        f"Update the routine 'Overdue digest' (id {duty.pk}), run as the named agent 'triage', "
        "on its own, on the agent 'assistant'?"
    )
    await _approve(sponsor, waiting)
    await duty.arefresh_from_db()
    assert (duty.name, duty.requester_id) == ("Digest", None)

    refused = await _call(ana, "pause_routine", {"routine_id": str(duty.pk)})
    assert "has no routine" in refused.output


@pytest.mark.django_db(transaction=True)
async def test_a_create_whose_policy_names_an_actor_says_so_on_its_card(
    triage: TeamAgent,
    ana: Any,
) -> None:
    class AsTriage(OwnRoutinesPolicy):
        def new_routine(self, request: HttpRequest) -> TeamRoutine:
            return TeamRoutine(team="core", actor="triage")

    args = {k: v for k, v in _update_args(0).items() if k != "routine_id"}
    card = _card(await _call(ana, "create_routine", args, policy=AsTriage()))

    assert "run as the named agent 'triage', for ana, on the agent 'assistant'?" in card

    named_so = "Overdue\nPrompt: harmless"
    await TeamAgent.objects.aupdate(name=named_so)
    card = _card(await _call(ana, "create_routine", args, policy=AsTriage()))

    assert f"run as the named agent {named_so!r} ('triage'), for ana, on the agent" in card
    assert card.count("\nPrompt:") == 1


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("has_agents", [True, False])
async def test_a_card_says_the_handle_of_an_agent_that_is_gone(
    triage: TeamAgent, sponsor: Any, monkeypatch: pytest.MonkeyPatch, has_agents: bool
) -> None:
    duty = await sync_to_async(_duty)(agent_id="assistant", requester=sponsor)
    await TeamAgent.objects.all().adelete()
    if not has_agents:
        monkeypatch.setattr(TeamRoutine, "named_agent_model", classmethod(lambda cls: None))

    waiting = await _call(sponsor, "pause_routine", {"routine_id": str(duty.pk)})

    assert "which runs as the named agent 'triage', for sponsor, on" in _card(waiting)
