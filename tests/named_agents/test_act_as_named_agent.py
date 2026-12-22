from __future__ import annotations

from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any

import pytest
from django.contrib.auth.models import AnonymousUser
from django_service_specs import ActingFor, PrincipalUnavailable

from django_spec_agents import AgentDeps
from django_spec_agents.named_agents.act_as_named_agent import act_as_named_agent
from tests.named_agents.testapp.models import Bot, TeamAgent


@dataclass
class _TenantDeps(AgentDeps):
    tenant: str = ""


def test_the_agent_acts_first_and_the_person_stays_the_user(
    triage: TeamAgent, bot: Bot, ana: Any
) -> None:
    given = _TenantDeps(user=ana, tenant="acme")

    deps = act_as_named_agent(given, TeamAgent, "triage")

    assert deps.principal == ActingFor((bot, ana))
    assert deps.chain == (("agent", "triage"), ("user", str(ana.pk)))
    assert (type(deps), deps.user, deps.tenant) == (_TenantDeps, ana, "acme")
    assert (given.principal, given.chain) == (None, ())


def test_a_second_agent_goes_in_front_and_drops_no_link(
    triage: TeamAgent, bot: Bot, ana: Any, sponsor: Any
) -> None:
    research = Bot.objects.create(key="research-bot")
    TeamAgent.objects.create(
        handle="research", agent_id="r", identity_key="research-bot", sponsor=sponsor
    )

    first = act_as_named_agent(AgentDeps(user=ana), TeamAgent, "triage")
    deps = act_as_named_agent(first, TeamAgent, "research")

    assert deps.principal == ActingFor((research, bot, ana))
    assert deps.chain == (("agent", "research"), ("agent", "triage"), ("user", str(ana.pk)))


def test_a_lone_principal_with_a_name_is_kept_behind_the_agent(
    triage: TeamAgent, bot: Bot, ana: Any, sponsor: Any
) -> None:
    given = AgentDeps(user=ana, principal=sponsor, chain=(("user", sponsor.pk),))

    deps = act_as_named_agent(given, TeamAgent, "triage")

    assert deps.principal == ActingFor((bot, sponsor))
    assert deps.chain == (("agent", "triage"), ("user", sponsor.pk))


def test_a_principal_whose_links_have_no_names_is_refused(
    triage: TeamAgent, ana: Any, sponsor: Any
) -> None:
    given = AgentDeps(user=ana, principal=ActingFor((sponsor, ana)))

    with pytest.raises(ValueError, match="a principal with no chain"):
        act_as_named_agent(given, TeamAgent, "triage")


@pytest.mark.parametrize("user", [None, AnonymousUser()], ids=["none", "anonymous"])
def test_an_agent_never_acts_for_someone_unknown(triage: TeamAgent, user: Any) -> None:
    with pytest.raises(PrincipalUnavailable, match="has no one to act for"):
        act_as_named_agent(AgentDeps(user=user), TeamAgent, "triage")


def test_a_person_from_a_model_with_no_is_authenticated_counts(triage: TeamAgent, bot: Bot) -> None:
    member = SimpleNamespace(pk="m-1")

    deps = act_as_named_agent(AgentDeps(user=member), TeamAgent, "triage")

    assert deps.chain[-1] == ("user", "m-1")
    assert deps.principal.chain == (bot, member)


def test_an_agent_that_does_not_resolve_leaves_no_run_to_start(triage: TeamAgent, ana: Any) -> None:
    TeamAgent.objects.update(enabled=False)

    with pytest.raises(PrincipalUnavailable, match="is disabled"):
        act_as_named_agent(AgentDeps(user=ana), TeamAgent, "triage")
