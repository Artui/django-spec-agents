from __future__ import annotations

from django.apps import AppConfig


class ConnectorsTestAppConfig(AppConfig):
    name = "tests.connectors.testapp"
    label = "connectors_testapp"
    default_auto_field = "django.db.models.AutoField"
