from __future__ import annotations

from django.apps import apps
from django.conf import settings
from django.core import checks
from django.test import override_settings

from django_spec_agents.checks import check_configured_models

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
        ("django_spec_agents.E007", unguarded, checks.ERROR, "brings no sponsor."),
    ]
    assert [
        named
        for named, error in zip(
            ("agent_policy()", "identity_resolver()", "sponsor"), errors, strict=True
        )
        if named in (error.hint or "")
    ] == ["agent_policy()", "identity_resolver()", "sponsor"]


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
