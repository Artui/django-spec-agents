from __future__ import annotations

from django.apps import AppConfig


class WidgetsTestAppConfig(AppConfig):
    name = "tests.widgets.record.testapp"
    label = "widgets_testapp"
    default_auto_field = "django.db.models.AutoField"
