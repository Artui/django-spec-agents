from __future__ import annotations

from decimal import Decimal
from io import StringIO
from typing import Any

import pytest
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import models, router, transaction
from django.utils import timezone

from django_spec_agents import AgentDeps
from django_spec_agents.named_agents.abstract_named_agent import AbstractNamedAgent
from django_spec_agents.named_agents.act_as_named_agent import act_as_named_agent
from django_spec_agents.named_agents.disable_agents_without_steward import (
    disable_agents_without_steward,
)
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
    [({"email": ""}, "steward is its steward."), ({"is_active": False}, "steward is its steward.")],
    ids=["left-the-team", "deactivated"],
)
def test_the_sweep_disables_an_agent_whose_steward_is_lost(
    triage: TeamAgent, steward: Any, change: dict[str, Any], says: str
) -> None:
    assert disable_agents_without_steward(TeamAgent) == []
    type(steward).objects.filter(pk=steward.pk).update(**change)

    assert disable_agents_without_steward(TeamAgent) == ["triage"]
    assert disable_agents_without_steward(TeamAgent) == []

    assert _row() == (False, f"{says} No one may answer for it now.", 0)


def test_the_sweep_disables_an_agent_whose_steward_is_gone(triage: TeamAgent, steward: Any) -> None:
    steward.delete()

    assert disable_agents_without_steward(TeamAgent) == ["triage"]
    assert _row()[1] == "It has no steward. No one may answer for it now."


def test_a_check_that_raises_stops_neither_the_sweep_nor_that_agent(
    triage: TeamAgent, ana: Any, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    TeamAgent.objects.create(handle="other", agent_id="a", identity_key="k", steward=None)

    def breaks(*_: Any) -> bool:
        raise RuntimeError

    monkeypatch.setattr(TeamPolicy, "steward_valid", breaks)

    assert disable_agents_without_steward(TeamAgent) == ["other"]
    assert "'triage' could not be checked" in caplog.text


def test_an_agent_disabled_during_the_sweep_is_not_named(
    triage: TeamAgent, monkeypatch: pytest.MonkeyPatch
) -> None:
    def disabled_meanwhile(*_: Any) -> bool:
        TeamAgent.objects.update(enabled=False, paused_reason="by hand")
        return False

    monkeypatch.setattr(TeamPolicy, "steward_valid", disabled_meanwhile)

    assert disable_agents_without_steward(TeamAgent) == []
    assert _row()[1] == "by hand"


def test_the_command_disables_them_too(triage: TeamAgent, steward: Any) -> None:
    steward.delete()
    out = StringIO()

    call_command("run_due_routines", stdout=out)

    assert out.getvalue() == "named_agents_testapp.TeamAgent: 1 disabled\n"
    assert not _row()[0]


@pytest.mark.parametrize("fields", [None, ["enabled", "steward"]])
def test_only_a_valid_steward_enables_an_agent_again(
    triage: TeamAgent, ana: Any, steward: Any, fields: Any
) -> None:
    TeamAgent.objects.update(enabled=False, paused_reason="why", charter_failures=3, steward=ana)
    agent = TeamAgent.objects.get()
    agent.enabled = True
    for refused in (agent.save, agent.full_clean):
        with pytest.raises(ValidationError, match="Name a steward"):
            refused()
    assert _row() == (False, "why", 3)

    agent.steward = steward
    agent.full_clean()
    agent.save(update_fields=fields)

    assert _row() == (True, "", 0)


def test_another_write_to_a_disabled_agent_changes_neither_flag_nor_reason(
    triage: TeamAgent, ana: Any
) -> None:
    TeamAgent.objects.update(enabled=False, paused_reason="why", steward=ana)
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
    other = TeamAgent.objects.create(handle="new", agent_id="a", identity_key="k", steward=ana)

    other.save()

    assert TeamAgent.objects.get(pk=other.pk).enabled


def test_enabling_by_name_writes_the_steward_that_was_asked(
    triage: TeamAgent, ana: Any, steward: Any
) -> None:
    TeamAgent.objects.update(enabled=False, steward=ana)
    agent = TeamAgent.objects.get()
    agent.enabled, agent.steward = True, steward

    agent.save(update_fields=["enabled"])

    assert TeamAgent.objects.get().steward == steward


def _undone(agent: TeamAgent, times: int = 1, **kwargs: Any) -> None:
    """Enable the agent, and disable it between, in a savepoint that is rolled back."""
    with pytest.raises(ZeroDivisionError), transaction.atomic():
        for enabled in [True, False, True][-(2 * times - 1) :]:
            agent.enabled = enabled
            agent.save(**kwargs)
        raise ZeroDivisionError


@pytest.mark.parametrize("fields", [None, ["enabled"]])
@pytest.mark.parametrize("times", [1, 2])
def test_an_enable_that_was_rolled_back_can_be_done_again(
    triage: TeamAgent, times: int, fields: Any
) -> None:
    TeamAgent.objects.update(enabled=False, paused_reason="why", charter_failures=3)
    agent = TeamAgent.objects.get()
    _undone(agent, times, update_fields=fields)
    assert _row() == (False, "why", 3)

    agent.save(update_fields=fields)

    assert _row() == (True, "", 0)


def test_an_enable_that_was_rolled_back_still_needs_a_valid_steward(
    triage: TeamAgent, ana: Any
) -> None:
    TeamAgent.objects.update(enabled=False, paused_reason="why")
    agent = TeamAgent.objects.get()
    _undone(agent)

    agent.steward = ana
    for refused in (agent.save, agent.full_clean):
        with pytest.raises(ValidationError, match="Name a steward"):
            refused()


def test_an_agent_left_disabled_after_a_rolled_back_enable_keeps_its_reason(
    triage: TeamAgent,
) -> None:
    TeamAgent.objects.update(enabled=False, paused_reason="why")
    agent = TeamAgent.objects.get()
    _undone(agent)

    agent.enabled = False
    agent.save()
    assert _row() == (False, "why", 0)

    agent.paused_reason = "On leave."
    agent.save()
    assert _row() == (False, "On leave.", 0)


@pytest.mark.parametrize("fields", [None, ["enabled"]])
def test_a_pause_after_an_enable_stays_though_its_reason_is_the_old_one(
    triage: TeamAgent, fields: Any
) -> None:
    TeamAgent.objects.update(enabled=False, paused_reason="why")
    agent = TeamAgent.objects.get()
    agent.enabled = True
    agent.save(update_fields=fields)
    TeamAgent.objects.update(enabled=False, paused_reason="why")

    agent.save()

    assert _row() == (False, "why", 0)


def test_a_pause_after_an_enable_stays_though_the_clock_stood_still(
    triage: TeamAgent, monkeypatch: pytest.MonkeyPatch
) -> None:
    TeamAgent.objects.update(enabled=False, paused_reason="old")
    agent = TeamAgent.objects.get()
    monkeypatch.setattr(timezone, "now", lambda: agent.updated_at)
    agent.enabled = True
    agent.save()
    TeamAgent.objects.update(enabled=False, paused_reason="new")

    agent.save()

    assert _row() == (False, "new", 0)


@pytest.mark.parametrize("reason", ["", "On leave."])
def test_an_instance_read_before_a_pause_and_disabled_keeps_the_reason_of_the_pause(
    triage: TeamAgent, reason: str
) -> None:
    TeamAgent.objects.update(enabled=False, paused_reason="why")

    triage.enabled, triage.paused_reason = False, reason
    triage.save()

    assert (_row(), triage.paused_reason) == ((False, "why", 0), "why")


def test_a_reason_no_one_changed_follows_the_row(triage: TeamAgent) -> None:
    TeamAgent.objects.update(enabled=False, paused_reason="old")
    agent, partial = TeamAgent.objects.get(), TeamAgent.objects.defer("paused_reason").get()
    TeamAgent.objects.update(paused_reason="new")

    agent.save()
    assert (_row(), agent.paused_reason) == ((False, "new", 0), "new")

    partial.paused_reason = ""
    partial.save()
    assert _row() == (False, "", 0)


def test_a_reason_reloaded_or_written_by_name_is_the_one_last_read(triage: TeamAgent) -> None:
    TeamAgent.objects.update(enabled=False, paused_reason="old")
    agent = TeamAgent.objects.get()
    agent.paused_reason = "mine"
    agent.save(update_fields=["paused_reason"])
    TeamAgent.objects.update(paused_reason="new")
    agent.save()
    assert _row() == (False, "new", 0)

    TeamAgent.objects.update(paused_reason="newer")
    agent.refresh_from_db(fields=["paused_reason"])
    TeamAgent.objects.update(paused_reason="newest")
    agent.save()
    assert _row() == (False, "newest", 0)


def test_a_save_asks_the_database_it_writes_to(
    triage: TeamAgent, monkeypatch: pytest.MonkeyPatch
) -> None:
    def by_the_row(*_: Any, **hints: Any) -> str:
        return "default" if hints.get("instance") is triage else "elsewhere"

    TeamAgent.objects.update(enabled=False, paused_reason="why")
    monkeypatch.setattr(router, "db_for_write", by_the_row)

    triage.save()

    assert _row() == (False, "why", 0)


def test_a_save_sees_a_pause_its_default_manager_hides(
    triage: TeamAgent, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Enabled(models.Manager):
        def get_queryset(self) -> Any:
            return super().get_queryset().filter(enabled=True)

    manager = Enabled()
    manager.model = TeamAgent
    TeamAgent.objects.update(enabled=False, paused_reason="why")
    monkeypatch.setitem(vars(TeamAgent._meta), "default_manager", manager)

    triage.save()

    assert _row() == (False, "why", 0)


def test_a_save_takes_its_arguments_by_position_too(triage: TeamAgent) -> None:
    TeamAgent.objects.update(enabled=False, paused_reason="why")

    triage.agent_id = "other"
    triage.save(False, False, "default", ["agent_id"])
    assert (triage.enabled, _row()) == (True, (False, "why", 0))

    triage.save(False, False, "default")
    assert (triage.enabled, _row()) == (False, (False, "why", 0))


def test_a_changed_reason_outlives_a_reload_and_a_save_of_other_fields(triage: TeamAgent) -> None:
    TeamAgent.objects.update(enabled=False, paused_reason="why")
    agent = TeamAgent.objects.get()

    agent.paused_reason = "On leave."
    agent.refresh_from_db(fields=["agent_id"])
    agent.save(update_fields=["agent_id"])
    agent.save(update_fields=["enabled"])
    assert _row() == (False, "why", 0)

    agent.save()
    assert _row() == (False, "On leave.", 0)


def test_a_reason_taken_from_the_row_is_not_a_change(triage: TeamAgent) -> None:
    TeamAgent.objects.update(enabled=False, paused_reason="old")
    agent = TeamAgent.objects.get()
    TeamAgent.objects.update(paused_reason="new")
    agent.save(update_fields=["enabled"])
    TeamAgent.objects.update(paused_reason="newer")

    agent.save()

    assert _row() == (False, "newer", 0)


def test_a_reason_cleared_by_an_enable_that_failed_is_not_a_change(triage: TeamAgent) -> None:
    TeamAgent.objects.update(enabled=False, paused_reason="why")
    agent = TeamAgent.objects.get()
    agent.enabled = True
    with pytest.raises(ValueError, match="force"):
        agent.save(force_insert=True, force_update=True)

    agent.enabled = False
    agent.save()

    assert _row() == (False, "why", 0)


def _rolled_back(agent: TeamAgent, **kwargs: Any) -> None:
    with pytest.raises(ZeroDivisionError), transaction.atomic():
        agent.save(**kwargs)
        raise ZeroDivisionError


_BY_NAME = ["paused_reason"]


@pytest.mark.parametrize(("first", "again"), [(None, None), (_BY_NAME, None), (_BY_NAME, _BY_NAME)])
def test_a_reason_whose_write_was_rolled_back_can_be_written_again(
    triage: TeamAgent, first: Any, again: Any
) -> None:
    TeamAgent.objects.update(enabled=False, paused_reason="why")
    agent = TeamAgent.objects.get()
    agent.paused_reason = "On leave."
    _rolled_back(agent, update_fields=first)
    assert _row() == (False, "why", 0)

    agent.save(update_fields=again)

    assert _row() == (False, "On leave.", 0)


@pytest.mark.parametrize("fields", [None, ["paused_reason"]])
def test_a_written_reason_that_another_changes_back_follows_the_row(
    triage: TeamAgent, fields: Any
) -> None:
    TeamAgent.objects.update(enabled=False, paused_reason="why")
    agent = TeamAgent.objects.get()
    agent.paused_reason = "On leave."
    agent.save(update_fields=fields)
    TeamAgent.objects.update(paused_reason="why")

    agent.save()

    assert _row() == (False, "why", 0)


def test_a_save_that_names_the_reason_keeps_that_of_a_pause_it_has_not_seen(
    triage: TeamAgent,
) -> None:
    TeamAgent.objects.update(enabled=False, paused_reason="why")

    triage.agent_id = "other"
    triage.save(update_fields=["agent_id", "paused_reason"])

    assert (_row(), TeamAgent.objects.get().agent_id) == ((False, "why", 0), "other")


def test_a_save_that_names_only_the_reason_leaves_the_flag_to_a_later_one(
    triage: TeamAgent,
) -> None:
    TeamAgent.objects.update(enabled=False, paused_reason="why", charter_failures=3)
    agent = TeamAgent.objects.get()

    agent.enabled, agent.paused_reason = True, "On leave."
    agent.save(update_fields=["paused_reason"])
    assert (_row(), agent.enabled) == ((False, "On leave.", 3), True)

    agent.save()
    assert _row() == (True, "", 0)


@pytest.mark.parametrize("fields", [None, ["enabled"]])
def test_a_disable_that_was_rolled_back_does_not_let_a_save_undo_a_pause(
    triage: TeamAgent, fields: Any
) -> None:
    triage.enabled = False
    _rolled_back(triage, update_fields=fields)
    TeamAgent.objects.update(enabled=False, paused_reason="why")

    triage.enabled = True
    triage.save(update_fields=fields)
    assert (_row(), triage.enabled) == ((False, "why", 0), False)

    triage.enabled = True
    triage.save(update_fields=fields)
    assert _row() == (True, "", 0)


@pytest.mark.parametrize("between", [False, True])
@pytest.mark.parametrize("fields", [None, ["enabled"]])
def test_a_disable_that_was_committed_can_be_followed_by_an_enable(
    triage: TeamAgent, fields: Any, between: bool
) -> None:
    triage.enabled = False
    triage.save(update_fields=fields)
    if between:
        other = TeamAgent.objects.get()
        other.agent_id = "other"
        other.save()

    triage.enabled = True
    triage.save(update_fields=fields)

    assert _row() == (True, "", 0)


def test_a_disable_is_followed_by_an_enable_though_the_clock_stood_still(
    triage: TeamAgent, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = triage.updated_at
    monkeypatch.setattr(timezone, "now", lambda: now)

    for enabled in (False, True):
        triage.enabled = enabled
        triage.save()

    assert _row() == (True, "", 0)


def test_a_pause_read_after_a_rolled_back_disable_can_be_undone(triage: TeamAgent) -> None:
    triage.enabled = False
    _rolled_back(triage)
    TeamAgent.objects.update(enabled=False, paused_reason="why")

    triage.refresh_from_db()
    triage.enabled = True
    triage.save()

    assert _row() == (True, "", 0)


def test_a_reload_of_a_disable_before_its_rollback_does_not_forget_it(triage: TeamAgent) -> None:
    triage.enabled = False
    with pytest.raises(ZeroDivisionError), transaction.atomic():
        triage.save()
        triage.refresh_from_db()
        raise ZeroDivisionError
    TeamAgent.objects.update(enabled=False, paused_reason="why")

    triage.enabled = True
    triage.save()

    assert _row() == (False, "why", 0)


@pytest.mark.parametrize("names", [["agent_id"], ["agent_id", "enabled"], []])
def test_update_fields_that_can_be_read_once_are_all_written(
    triage: TeamAgent, names: list[str]
) -> None:
    triage.agent_id, triage.enabled = "other", False

    triage.save(update_fields=(name for name in names))

    assert TeamAgent.objects.values_list("agent_id", "enabled").get() == (
        "other" if "agent_id" in names else "support",
        "enabled" not in names,
    )


def test_an_agent_left_disabled_by_a_save_that_was_rolled_back_can_be_enabled(
    triage: TeamAgent,
) -> None:
    TeamAgent.objects.update(enabled=False, paused_reason="why")
    agent = TeamAgent.objects.get()
    _rolled_back(agent)

    agent.enabled = True
    agent.save()

    assert _row() == (True, "", 0)


def test_a_disable_rolled_back_with_the_save_before_it_does_not_let_a_save_undo_a_pause(
    triage: TeamAgent,
) -> None:
    with pytest.raises(ZeroDivisionError), transaction.atomic():
        triage.save()
        triage.enabled = False
        triage.save()
        raise ZeroDivisionError
    TeamAgent.objects.update(enabled=False, paused_reason="why")

    triage.enabled = True
    triage.save()

    assert _row() == (False, "why", 0)


def test_a_reason_that_a_rolled_back_save_did_not_replace_is_not_a_change(
    triage: TeamAgent,
) -> None:
    TeamAgent.objects.update(enabled=False, paused_reason="why")
    agent = TeamAgent.objects.get()
    _rolled_back(agent)
    TeamAgent.objects.update(paused_reason="new")
    agent.refresh_from_db()
    TeamAgent.objects.update(paused_reason="why")

    agent.save()

    assert _row() == (False, "why", 0)


def test_a_rolled_back_disable_is_not_known_once_another_saved_the_agent(
    triage: TeamAgent,
) -> None:
    other = TeamAgent.objects.get()
    triage.enabled = False
    _rolled_back(triage)
    other.save()
    TeamAgent.objects.update(enabled=False, paused_reason="why")

    triage.enabled = True
    triage.save()

    assert _row() == (True, "", 0)


def test_an_instance_read_while_disabled_and_saved_after_an_enable_disables_again(
    triage: TeamAgent,
) -> None:
    TeamAgent.objects.update(enabled=False, paused_reason="why")
    stale = TeamAgent.objects.get()
    TeamAgent.objects.update(enabled=True, paused_reason="")

    stale.save()

    assert _row() == (False, "why", 0)
