from __future__ import annotations

from django.apps import AppConfig
from django.core import checks


class SpecAgentsConfig(AppConfig):
    """Opt-in app for the stored models; its checks refuse one missing what it needs."""

    name = "django_spec_agents"
    label = "django_spec_agents"
    verbose_name = "django-spec-agents"

    def ready(self) -> None:
        from django_spec_agents.check_configured_models import (  # noqa: PLC0415 - needs the app registry
            check_configured_models,
        )
        from django_spec_agents.check_connectors_extra import (  # noqa: PLC0415 - needs the app registry
            check_connectors_extra,
        )

        checks.register(check_configured_models)
        checks.register(check_connectors_extra)
