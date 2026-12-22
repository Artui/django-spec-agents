from __future__ import annotations

from typing import Any

import pytest
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django_service_specs import PrincipalUnavailable

from django_spec_agents.contrib.agent_users.agent_user_resolver import AgentUserResolver
from django_spec_agents.contrib.agent_users.models import AgentUser
from django_spec_agents.named_agents.resolve_named_agent import resolve_named_agent
from tests.named_agents.testapp.models import TeamAgent

pytestmark = pytest.mark.django_db


@pytest.fixture
def triage(monkeypatch: pytest.MonkeyPatch) -> TeamAgent:
    monkeypatch.setattr(
        TeamAgent, "identity_resolver", classmethod(lambda cls: AgentUserResolver())
    )
    sponsor = get_user_model().objects.create_user(username="sponsor", email="s@example.com")
    return TeamAgent.objects.create(
        handle="triage", agent_id="support", identity_key="triage", sponsor=sponsor
    )


def _agent_user() -> Any:
    user = get_user_model().objects.create_user(username="triage-agent")
    AgentUser.objects.create(user=user, identity_key="triage")
    return user


def test_a_named_agent_acts_as_its_profiles_user(triage: TeamAgent) -> None:
    user = _agent_user()

    assert resolve_named_agent(TeamAgent, "triage") == user
    assert str(user.agent_profile) == "triage"


def test_an_agent_whose_user_is_deactivated_or_missing_does_not_act(triage: TeamAgent) -> None:
    with pytest.raises(PrincipalUnavailable, match="has no identity"):
        resolve_named_agent(TeamAgent, "triage")

    user = _agent_user()
    user.is_active = False
    user.save()

    with pytest.raises(PrincipalUnavailable, match="has no identity that may act"):
        resolve_named_agent(TeamAgent, "triage")


def test_the_migration_is_what_the_model_declares() -> None:
    call_command("makemigrations", "django_spec_agents_agent_users", check=True, dry_run=True)
