from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest
from django.apps import apps
from django.conf import settings
from django.core import checks
from django.db import models
from django.test import override_settings
from django.test.utils import isolate_apps

from django_spec_agents.checks import check_configured_models
from django_spec_agents.named_agents import AbstractNamedAgent
from django_spec_agents.work_items import WorkQueue
from tests.named_agents.testapp.models import QUEUES, STORES, TeamAgent, TeamPolicy, TeamWork

WITH_UNGUARDED = [*settings.INSTALLED_APPS, "tests.named_agents.unguarded"]


def test_an_installed_named_agent_model_that_brings_all_three_passes() -> None:
    assert apps.get_model("named_agents_testapp", "TeamAgent").agent_policy() is not None
    assert check_configured_models() == []


@override_settings(INSTALLED_APPS=WITH_UNGUARDED)
def test_a_named_agent_model_is_refused_for_each_thing_it_leaves_out() -> None:
    unguarded = apps.get_model("named_agents_unguarded", "UnguardedAgent")
    errors = [e for e in check_configured_models() if e.obj is unguarded]

    assert [(e.id, e.obj, e.level, e.msg.split("AbstractNamedAgent and ")[1]) for e in errors] == [
        ("django_spec_agents.E005", unguarded, checks.ERROR, "brings no policy."),
        ("django_spec_agents.E006", unguarded, checks.ERROR, "brings no identity resolver."),
        ("django_spec_agents.E007", unguarded, checks.ERROR, "brings no steward."),
    ]
    assert [
        named
        for named, error in zip(
            ("agent_policy()", "identity_resolver()", "steward"), errors, strict=True
        )
        if named in (error.hint or "")
    ] == ["agent_policy()", "identity_resolver()", "steward"]


class _OldPolicy(TeamPolicy):
    """A policy written before the rename, on a base class that has the new method already."""

    def sponsor_valid(self, agent: Any) -> bool:
        return False


def test_a_policy_that_still_has_sponsor_valid_is_told_its_new_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(TeamAgent, "agent_policy", _OldPolicy)

    (error,) = check_configured_models()

    assert (error.id, error.level, error.obj) == (
        "django_spec_agents.E012",
        checks.ERROR,
        TeamAgent,
    )
    assert error.msg == (
        "named_agents_testapp.TeamAgent has a policy with sponsor_valid, which is called "
        "steward_valid now."
    )
    assert "Rename sponsor_valid on the policy to steward_valid" in (error.hint or "")


@isolate_apps("tests.named_agents.testapp")
def test_a_model_with_the_old_foreign_key_is_told_its_new_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class OldAgent(AbstractNamedAgent):
        sponsor = models.ForeignKey("auth.User", null=True, on_delete=models.SET_NULL)
        agent_policy = TeamAgent.agent_policy
        identity_resolver = TeamAgent.identity_resolver

        class Meta:
            app_label = "named_agents_testapp"

    monkeypatch.setattr(apps, "get_models", lambda: [OldAgent])

    (error,) = check_configured_models()

    assert (error.id, error.level, error.obj) == ("django_spec_agents.E007", checks.ERROR, OldAgent)
    assert "as sponsor" in (error.hint or "")
    assert "RenameField" in (error.hint or "")


@override_settings(INSTALLED_APPS=WITH_UNGUARDED)
def test_a_work_item_model_is_refused_for_each_thing_it_leaves_out() -> None:
    unguarded = apps.get_model("named_agents_unguarded", "UnguardedWork")
    errors = [e for e in check_configured_models() if e.obj is unguarded]

    assert [(e.id, e.level, e.msg.split("AbstractWorkItem and ")[1]) for e in errors] == [
        ("django_spec_agents.E008", checks.ERROR, "brings no named agent model."),
        ("django_spec_agents.E009", checks.ERROR, "brings no work queue."),
    ]
    assert "named_agent_model()" in (errors[0].hint or "")
    assert "work_queue()" in (errors[1].hint or "")


@pytest.mark.parametrize(
    ("enforced", "store", "ids"),
    [
        (True, None, ["django_spec_agents.E011"]),
        (True, object(), []),
        (False, None, []),
    ],
    ids=["nowhere-to-count", "a-store", "not-enforced"],
)
def test_a_work_item_model_that_enforces_budgets_needs_a_spend_store(
    monkeypatch: pytest.MonkeyPatch, enforced: bool, store: Any, ids: list[str]
) -> None:
    queue: Any = WorkQueue(queue=None, spec_name="work")  # ty: ignore[invalid-argument-type]
    monkeypatch.setitem(QUEUES, "team", replace(queue, enforce_budget=enforced))
    monkeypatch.setitem(STORES, "team", store)

    errors = check_configured_models()

    assert [error.id for error in errors] == ids
    for error in errors:
        assert (error.level, error.obj) == (checks.ERROR, TeamWork)
        assert "spend_store()" in (error.hint or "")


@override_settings(INSTALLED_APPS=WITH_UNGUARDED)
def test_a_model_that_enforces_budgets_with_no_agents_is_told_of_the_agents_alone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    unguarded = apps.get_model("named_agents_unguarded", "UnguardedWork")
    queue: Any = WorkQueue(queue=None, spec_name="work", enforce_budget=True)  # ty: ignore[invalid-argument-type]
    monkeypatch.setattr(unguarded, "work_queue", lambda: queue)

    errors = [e.id for e in check_configured_models() if e.obj is unguarded]

    assert errors == ["django_spec_agents.E008"]
