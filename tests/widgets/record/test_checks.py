from __future__ import annotations

import pytest
from django.apps import apps
from django.conf import settings
from django.core import checks
from django.core.management import call_command
from django.test import override_settings

from django_spec_agents.checks import check_configured_models

WITH_UNGUARDED = [*settings.INSTALLED_APPS, "tests.widgets.record.unguarded"]


@pytest.mark.django_db(databases=["default", "routed"])
def test_installed_widget_models_pass_every_check() -> None:
    assert apps.get_model("widgets_testapp", "TeamWidget").widget_policy() is not None
    assert checks.run_checks(app_configs=[apps.get_app_config("widgets_testapp")]) == []
    assert check_configured_models() == []


@override_settings(INSTALLED_APPS=WITH_UNGUARDED)
def test_a_widget_model_whose_policy_is_none_fails_the_check() -> None:
    unguarded = apps.get_model("widgets_unguarded", "UnguardedWidget")
    errors = check_configured_models()

    assert [(error.id, error.obj, error.level) for error in errors] == [
        ("django_spec_agents.E004", unguarded, checks.ERROR)
    ]
    assert "UnguardedWidget subclasses AbstractWidget" in errors[0].msg
    assert "widget_policy()" in (errors[0].hint or "")


@pytest.mark.django_db
def test_a_consumers_migration_holds_the_widget_and_the_pin() -> None:
    call_command("makemigrations", "widgets_testapp", check=True, dry_run=True, verbosity=0)
