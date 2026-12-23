from __future__ import annotations

from decimal import Decimal
from io import StringIO
from typing import Any

import pytest
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import router

from django_spec_agents import AgentDeps
from django_spec_agents.named_agents.abstract_named_agent import AbstractNamedAgent
from django_spec_agents.named_agents.act_as_named_agent import act_as_named_agent
from django_spec_agents.named_agents.disable_unsponsored_agents import disable_unsponsored_agents
from django_spec_agents.named_agents.utils import charter_of
from tests.named_agents.testapp.models import STORES, TeamAgent, TeamPolicy


def _row() -> tuple[bool, str, int]:
    return TeamAgent.objects.values_list("enabled", "paused_reason", "charter_failures").get()


def test_a_new_agent_has_an_empty_charter(triage: TeamAgent) -> None:
    charter = charter_of(TeamAgent, "triage")

    assert (charter.tools, charter.run_usd, charter.day_usd) == (frozenset(), None, None)


def test_a_model_names_no_spend_store_by_default() -> None:
    assert AbstractNamedAgent.spend_store() is None


def test_an_agent_working_for_a_person_carries_its_ceilings(
    triage: TeamAgent, ana: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(STORES, "team", store := object())
    TeamAgent.objects.update(charter_run_usd="1.5", charter_day_usd=9)

    charter = act_as_named_agent(AgentDeps(user=ana), TeamAgent, "triage").charter

    assert (charter.handle, charter.store) == ("triage", store)
    assert (charter.run_usd, charter.day_usd) == (Decimal("1.5"), Decimal(9))


def test_failures_in_a_row_disable_the_agent_and_a_success_starts_over(triage: TeamAgent) -> None:
    settle = charter_of(TeamAgent, "triage").settle

    settle("down", False)
    settle("down", False)
    assert _row() == (True, "", 2)
    settle(None, False)
    assert _row() == (True, "", 0)
    for _ in range(3):
        settle("down", False)

    assert _row() == (False, "Its own work failed too often in a row: down", 3)


def test_an_agent_with_no_failure_limit_goes_on(triage: TeamAgent) -> None:
    TeamAgent.objects.update(charter_max_failures=None)

    for _ in range(9):
        charter_of(TeamAgent, "triage").settle("down", False)

    assert _row() == (True, "", 9)


def test_a_stop_disables_the_agent_at_once_and_keeps_an_earlier_reason(triage: TeamAgent) -> None:
    settle = charter_of(TeamAgent, "triage").settle

    settle("too dear", True)
    settle("again", True)

    assert _row() == (False, "Its own work was stopped: too dear", 0)


@pytest.mark.parametrize(
    ("change", "says"),
    [({"email": ""}, "sponsor is its sponsor."), ({"is_active": False}, "sponsor is its sponsor.")],
    ids=["left-the-team", "deactivated"],
)
def test_the_sweep_disables_an_agent_whose_sponsor_is_lost(
    triage: TeamAgent, sponsor: Any, change: dict[str, Any], says: str
) -> None:
    assert disable_unsponsored_agents(TeamAgent) == []
    type(sponsor).objects.filter(pk=sponsor.pk).update(**change)

    assert disable_unsponsored_agents(TeamAgent) == ["triage"]
    assert disable_unsponsored_agents(TeamAgent) == []

    assert _row() == (False, f"{says} No one may answer for it now.", 0)


def test_the_sweep_disables_an_agent_whose_sponsor_is_gone(triage: TeamAgent, sponsor: Any) -> None:
    sponsor.delete()

    assert disable_unsponsored_agents(TeamAgent) == ["triage"]
    assert _row()[1] == "It has no sponsor. No one may answer for it now."


def test_a_check_that_raises_stops_neither_the_sweep_nor_that_agent(
    triage: TeamAgent, ana: Any, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    TeamAgent.objects.create(handle="other", agent_id="a", identity_key="k", sponsor=None)

    def breaks(*_: Any) -> bool:
        raise RuntimeError

    monkeypatch.setattr(TeamPolicy, "sponsor_valid", breaks)

    assert disable_unsponsored_agents(TeamAgent) == ["other"]
    assert "'triage' could not be checked" in caplog.text


def test_an_agent_disabled_during_the_sweep_is_not_named(
    triage: TeamAgent, monkeypatch: pytest.MonkeyPatch
) -> None:
    def disabled_meanwhile(*_: Any) -> bool:
        TeamAgent.objects.update(enabled=False, paused_reason="by hand")
        return False

    monkeypatch.setattr(TeamPolicy, "sponsor_valid", disabled_meanwhile)

    assert disable_unsponsored_agents(TeamAgent) == []
    assert _row()[1] == "by hand"


def test_the_command_disables_them_too(triage: TeamAgent, sponsor: Any) -> None:
    sponsor.delete()
    out = StringIO()

    call_command("run_due_routines", stdout=out)

    assert out.getvalue() == "named_agents_testapp.TeamAgent: 1 disabled\n"
    assert not _row()[0]


@pytest.mark.parametrize("fields", [None, ["enabled", "sponsor"]])
def test_only_a_valid_sponsor_enables_an_agent_again(
    triage: TeamAgent, ana: Any, sponsor: Any, fields: Any
) -> None:
    TeamAgent.objects.update(enabled=False, paused_reason="why", charter_failures=3, sponsor=ana)
    agent = TeamAgent.objects.get()
    agent.enabled = True
    for refused in (agent.save, agent.full_clean):
        with pytest.raises(ValidationError, match="Name a sponsor"):
            refused()
    assert _row() == (False, "why", 3)

    agent.sponsor = sponsor
    agent.full_clean()
    agent.save(update_fields=fields)

    assert _row() == (True, "", 0)


def test_another_write_to_a_disabled_agent_changes_neither_flag_nor_reason(
    triage: TeamAgent, ana: Any
) -> None:
    TeamAgent.objects.update(enabled=False, paused_reason="why", sponsor=ana)
    agent = TeamAgent.objects.get()
    agent.agent_id = "other"
    agent.save()
    agent.enabled = True
    agent.save(update_fields=["agent_id"])

    assert _row() == (False, "why", 0)


def test_the_database_a_save_names_is_the_one_asked(
    triage: TeamAgent, monkeypatch: pytest.MonkeyPatch
) -> None:
    TeamAgent.objects.update(enabled=False, paused_reason="why")
    triage.refresh_from_db()
    triage.enabled = True
    monkeypatch.setattr(router, "db_for_write", lambda *_args, **_hints: "elsewhere")

    triage.save(using="default")

    assert _row() == (True, "", 0)


def test_an_instance_read_before_a_pause_does_not_undo_it(triage: TeamAgent) -> None:
    stale = TeamAgent.objects.get()
    TeamAgent.objects.update(enabled=False, paused_reason="why", charter_failures=3)

    for held in (stale, triage):
        held.agent_id = "other"
        held.save(using="default")
        assert (_row(), held.enabled) == ((False, "why", 3), False)

    stale.enabled = True
    stale.save()
    assert _row() == (True, "", 0)


@pytest.mark.parametrize("fields", [None, ["enabled"], ["agent_id"]])
@pytest.mark.parametrize("named", [True, False])
def test_an_agent_reloaded_as_disabled_can_be_enabled(
    triage: TeamAgent, fields: Any, named: bool
) -> None:
    TeamAgent.objects.update(enabled=False, paused_reason="why")
    agent = TeamAgent.objects.get() if fields == ["agent_id"] else triage

    if fields == ["agent_id"]:
        agent.enabled = True
    agent.refresh_from_db(fields=fields) if named else agent.refresh_from_db(None, fields)
    agent.enabled = True
    agent.save(update_fields=["agent_id"])
    assert _row() == (False, "why", 0)

    agent.save()
    assert _row() == (True, "", 0)


def test_an_agent_enabled_meanwhile_is_not_enabled_twice(triage: TeamAgent) -> None:
    TeamAgent.objects.update(enabled=False)
    agent = TeamAgent.objects.get()
    TeamAgent.objects.update(enabled=True, charter_failures=2)

    agent.enabled = True
    agent.save()

    assert _row() == (True, "", 2)


def test_a_person_may_write_why_a_disabled_agent_is_paused(triage: TeamAgent) -> None:
    TeamAgent.objects.update(enabled=False, paused_reason="why")
    agent = TeamAgent.objects.get()

    agent.paused_reason = "On leave."
    agent.save()

    assert _row() == (False, "On leave.", 0)


def test_a_save_leaves_the_failure_count_to_the_duties(triage: TeamAgent) -> None:
    TeamAgent.objects.update(charter_failures=2)

    triage.save()

    assert _row() == (True, "", 2)


def test_another_disabled_agent_does_not_disable_this_one(triage: TeamAgent, ana: Any) -> None:
    TeamAgent.objects.update(enabled=False)
    other = TeamAgent.objects.create(handle="new", agent_id="a", identity_key="k", sponsor=ana)

    other.save()

    assert TeamAgent.objects.get(pk=other.pk).enabled


def test_enabling_by_name_writes_the_sponsor_that_was_asked(
    triage: TeamAgent, ana: Any, sponsor: Any
) -> None:
    TeamAgent.objects.update(enabled=False, sponsor=ana)
    agent = TeamAgent.objects.get()
    agent.enabled, agent.sponsor = True, sponsor

    agent.save(update_fields=["enabled"])

    assert TeamAgent.objects.get().sponsor == sponsor
