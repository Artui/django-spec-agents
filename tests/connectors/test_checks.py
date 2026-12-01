from __future__ import annotations

from django.apps import apps
from django.conf import settings
from django.core import checks
from django.test import override_settings

from django_spec_agents.checks import check_configured_models

WITH_UNGUARDED = [*settings.INSTALLED_APPS, "tests.connectors.unguarded"]


def test_installed_connector_models_with_a_policy_pass() -> None:
    assert apps.get_model("connectors_testapp", "TenantConnector").connector_policy() is not None
    assert check_configured_models() == []


@override_settings(INSTALLED_APPS=WITH_UNGUARDED)
def test_a_connector_model_whose_policy_is_none_fails_the_check() -> None:
    unguarded = apps.get_model("connectors_unguarded", "UnguardedConnector")
    errors = check_configured_models()

    assert [(error.id, error.obj, error.level) for error in errors] == [
        ("django_spec_agents.E003", unguarded, checks.ERROR)
    ]
    assert "UnguardedConnector subclasses AbstractConnector" in errors[0].msg
    assert "connector_policy()" in (errors[0].hint or "")
