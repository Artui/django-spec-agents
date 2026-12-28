from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest
from django.apps import apps
from django.conf import settings
from django.core import checks
from django.core.management import call_command
from django.core.management.base import SystemCheckError
from django.test import override_settings

from django_spec_agents.check_connectors_extra import check_connectors_extra

WITHOUT_CONNECTORS = [app for app in settings.INSTALLED_APPS if app != "tests.connectors.testapp"]


@pytest.fixture
def blocked(monkeypatch: pytest.MonkeyPatch) -> None:
    # What `None` in `sys.modules` does to an import is what a missing package does.
    for name in [m for m in sys.modules if m.partition(".")[0] in {"fastmcp", "mcp"}]:
        monkeypatch.setitem(sys.modules, name, None)
    for name in ("fastmcp", "mcp"):
        monkeypatch.setitem(sys.modules, name, None)
    monkeypatch.delitem(sys.modules, "pydantic_ai.mcp", raising=False)


def test_the_extra_missing_under_an_installed_connector_model_is_an_error(blocked: None) -> None:
    connector = apps.get_model("connectors_testapp", "TenantConnector")

    [error] = check_connectors_extra()

    assert (error.id, error.obj, error.level) == (
        "django_spec_agents.E010",
        connector,
        checks.ERROR,
    )
    assert "the [connectors] extra" in error.msg
    assert error.hint == 'Install it: pip install "django-spec-agents[connectors]"'


@pytest.mark.django_db(databases=["default", "routed"])
def test_manage_py_check_fails_without_the_extra(blocked: None) -> None:
    with pytest.raises(SystemCheckError, match=r"django_spec_agents\.E010"):
        call_command("check")


def test_the_extra_installed_passes() -> None:
    assert check_connectors_extra() == []


@override_settings(INSTALLED_APPS=WITHOUT_CONNECTORS)
def test_no_connector_model_passes_without_the_extra(blocked: None) -> None:
    assert check_connectors_extra() == []


def test_no_connector_model_imports_nothing_of_the_extra() -> None:
    script = """
import json, sys
import django
from django.conf import settings
settings.configure(INSTALLED_APPS=[
    "django.contrib.contenttypes", "django.contrib.auth", "django_spec_agents"
])
django.setup()
from django.core.checks import registry, run_checks
names = [check.__name__ for check in registry.registry.get_checks()]
found = [message.id for message in run_checks()]
loaded = [m for m in ("fastmcp", "mcp", "pydantic_ai.mcp") if m in sys.modules]
print(json.dumps([("check_connectors_extra" in names), found, loaded]))
"""
    env = {k: v for k, v in os.environ.items() if not k.startswith(("COV_CORE_", "COVERAGE_"))}
    env.pop("DJANGO_SETTINGS_MODULE", None)

    result = subprocess.run(
        [sys.executable, "-c", script], env=env, capture_output=True, text=True, timeout=120
    )

    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout.splitlines()[-1]) == [True, [], []]
