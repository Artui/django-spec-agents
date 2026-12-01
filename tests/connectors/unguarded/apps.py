from __future__ import annotations

from django.apps import AppConfig


class UnguardedConnectorsConfig(AppConfig):
    name = "tests.connectors.unguarded"
    label = "connectors_unguarded"
    default_auto_field = "django.db.models.AutoField"
