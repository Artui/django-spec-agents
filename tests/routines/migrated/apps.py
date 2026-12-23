from __future__ import annotations

from django.apps import AppConfig


class RoutinesMigratedConfig(AppConfig):
    name = "tests.routines.migrated"
    label = "routines_migrated"
    default_auto_field = "django.db.models.AutoField"
