from __future__ import annotations

from typing import Any

import pytest
from django.contrib.auth import get_user_model
from django.core.exceptions import ImproperlyConfigured
from django.core.management import call_command
from django.db import IntegrityError, transaction
from django_service_specs import PrincipalUnavailable

from django_spec_agents.contrib.agent_users.agent_user_resolver import AgentUserResolver
from django_spec_agents.contrib.agent_users.create_agent_user import create_agent_user
from django_spec_agents.contrib.agent_users.models import AgentUser
from django_spec_agents.named_agents.resolve_named_agent import resolve_named_agent
from tests.named_agents.testapp.models import TeamAgent

pytestmark = pytest.mark.django_db


@pytest.fixture
def triage(monkeypatch: pytest.MonkeyPatch) -> TeamAgent:
    monkeypatch.setattr(
        TeamAgent, "identity_resolver", classmethod(lambda cls: AgentUserResolver())
    )
    steward = get_user_model().objects.create_user(username="steward", email="s@example.com")
    return TeamAgent.objects.create(
        handle="triage", agent_id="support", identity_key="triage", steward=steward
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


class _ReadsElsewhere:
    """Reads the profile from a database that is not there, as a replica that is behind."""

    def db_for_read(self, model: Any, **hints: Any) -> str | None:
        return "replica" if model is AgentUser and not hints else None


def test_an_account_just_made_is_read_where_it_was_written(
    triage: TeamAgent, settings: Any
) -> None:
    settings.DATABASE_ROUTERS = [_ReadsElsewhere()]

    account = create_agent_user("triage")

    assert resolve_named_agent(TeamAgent, "triage") == account.user


def test_the_user_made_for_an_agent_can_do_nothing_and_cannot_sign_in(db: None) -> None:
    user = create_agent_user("triage", is_staff=True, is_superuser=True, first_name="T").user
    user.refresh_from_db()

    assert (user.username, user.first_name) == ("triage", "T")
    assert (user.is_active, user.is_staff, user.is_superuser) == (True, False, False)
    assert not user.has_usable_password()
    assert user.get_all_permissions() == set()


def test_a_user_who_has_the_name_already_is_not_taken_over(db: None) -> None:
    get_user_model().objects.create_user(username="triage")

    with pytest.raises(IntegrityError):
        create_agent_user("triage")


def test_a_user_named_by_its_key_is_not_taken_over(db: None) -> None:
    boss = get_user_model().objects.create_user(username="boss")

    with pytest.raises(IntegrityError), transaction.atomic():
        create_agent_user("triage", pk=boss.pk)

    assert get_user_model().objects.get().username == "boss"


def test_a_user_model_people_sign_in_to_by_email_is_given_one(
    db: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_user_model(), "USERNAME_FIELD", "email")

    with pytest.raises(ImproperlyConfigured, match=r"create_agent_user\(email=\.\.\.\)"):
        create_agent_user("triage", username="triage")

    user = create_agent_user("triage", username="triage", email="triage@agents.test").user
    assert user.email == "triage@agents.test"
