from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest
from django.core.exceptions import ImproperlyConfigured
from django_service_specs import (
    ActingFor,
    PrincipalUnavailable,
    resolve_acting_for,
)

from django_spec_agents.named_agents.named_agent_principals import named_agent_principals
from django_spec_agents.named_agents.resolve_named_agent import resolve_named_agent
from tests.named_agents.testapp.models import Bot, TeamAgent


def _disable(agent: TeamAgent) -> None:
    TeamAgent.objects.update(enabled=False)


def _take_the_steward_off(agent: TeamAgent) -> None:
    agent.steward.delete()


def _deactivate_the_steward(agent: TeamAgent) -> None:
    agent.steward.is_active = False
    agent.steward.save()


def _take_the_steward_off_the_team(agent: TeamAgent) -> None:
    agent.steward.email = ""
    agent.steward.save()


def _forget_the_identity(agent: TeamAgent) -> None:
    Bot.objects.all().delete()


def _answer_with_no_identity(agent: TeamAgent) -> None:
    TeamAgent.objects.update(identity_key="nobody")


def _deactivate_the_identity(agent: TeamAgent) -> None:
    Bot.objects.update(is_active=False)


def _delete(agent: TeamAgent) -> None:
    agent.delete()


REFUSALS = [
    (_delete, "No named agent has the handle"),
    (_disable, "is disabled"),
    (_take_the_steward_off, "has no steward who may answer"),
    (_deactivate_the_steward, "has no steward who may answer"),
    (_take_the_steward_off_the_team, "has no steward who may answer"),
    (_forget_the_identity, "has no identity."),
    (_answer_with_no_identity, "has no identity that may act"),
    (_deactivate_the_identity, "has no identity that may act"),
]


def test_an_enabled_agent_with_a_valid_steward_acts_as_its_identity(
    triage: TeamAgent, bot: Bot
) -> None:
    assert resolve_named_agent(TeamAgent, "triage") == bot


@pytest.mark.parametrize(("change", "message"), REFUSALS, ids=lambda v: getattr(v, "__name__", ""))
def test_an_agent_that_may_not_act_is_refused(
    triage: TeamAgent, change: Callable[[TeamAgent], None], message: str
) -> None:
    change(triage)

    with pytest.raises(PrincipalUnavailable, match=message):
        resolve_named_agent(TeamAgent, "triage")


@pytest.mark.parametrize(("change", "message"), REFUSALS, ids=lambda v: getattr(v, "__name__", ""))
def test_a_queued_chain_is_refused_whole_when_its_agent_may_no_longer_act(
    triage: TeamAgent, ana: Any, change: Callable[[TeamAgent], None], message: str
) -> None:
    pairs = [("agent", "triage"), ("user", str(ana.pk))]
    change(triage)

    with pytest.raises(PrincipalUnavailable, match=message):
        resolve_acting_for(pairs, principal_resolvers=named_agent_principals(TeamAgent))


def test_a_queued_chain_resolves_back_to_the_same_principals(
    triage: TeamAgent, bot: Bot, ana: Any
) -> None:
    pairs = [["agent", "triage"], ["user", str(ana.pk)]]

    resolved = resolve_acting_for(pairs, principal_resolvers=named_agent_principals(TeamAgent))

    assert resolved == ActingFor((bot, ana))


@pytest.mark.parametrize("left_out", ["agent_policy", "identity_resolver"])
def test_a_model_that_brings_no_policy_or_identities_resolves_no_agent(
    triage: TeamAgent, monkeypatch: pytest.MonkeyPatch, left_out: str
) -> None:
    monkeypatch.setattr(TeamAgent, left_out, classmethod(lambda cls: None))

    with pytest.raises(ImproperlyConfigured, match="TeamAgent resolves no agent"):
        resolve_named_agent(TeamAgent, "triage")
