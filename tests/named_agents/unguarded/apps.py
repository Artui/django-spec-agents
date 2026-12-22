from __future__ import annotations

from django.apps import AppConfig


class UnguardedNamedAgentsConfig(AppConfig):
    name = "tests.named_agents.unguarded"
    label = "named_agents_unguarded"
    default_auto_field = "django.db.models.AutoField"
