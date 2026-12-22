from __future__ import annotations

from django.apps import AppConfig


class NamedAgentsTestAppConfig(AppConfig):
    name = "tests.named_agents.testapp"
    label = "named_agents_testapp"
    default_auto_field = "django.db.models.AutoField"
