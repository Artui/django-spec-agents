from __future__ import annotations

from collections.abc import Sequence

from django.apps import AppConfig, apps
from django.core.checks import CheckMessage, Error

from django_spec_agents.connectors.abstract_connector import AbstractConnector


def check_connectors_extra(
    app_configs: Sequence[AppConfig] | None = None, **kwargs: object
) -> list[CheckMessage]:
    """An `Error` per installed connector model when the `[connectors]` extra cannot be imported."""
    models = [model for model in apps.get_models() if issubclass(model, AbstractConnector)]
    if not models:
        return []
    try:
        import pydantic_ai.mcp  # noqa: F401, PLC0415 - the [connectors] extra
    except ImportError as error:
        return [
            Error(
                f"{model._meta.label} subclasses AbstractConnector, and the [connectors] extra it "
                f"runs on cannot be imported: {error}",
                hint='Install it: pip install "django-spec-agents[connectors]"',
                obj=model,
                id="django_spec_agents.E010",
            )
            for model in models
        ]
    return []
