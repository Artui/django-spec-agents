from __future__ import annotations

from django.apps import AppConfig


class UnguardedWidgetsConfig(AppConfig):
    name = "tests.widgets.record.unguarded"
    label = "widgets_unguarded"
    default_auto_field = "django.db.models.AutoField"
