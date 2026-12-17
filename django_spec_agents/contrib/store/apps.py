from __future__ import annotations

from django.apps import AppConfig, apps
from django.db.models.signals import post_delete


class StoreConfig(AppConfig):
    """Opt-in app providing the reference persistence models and stores."""

    name = "django_spec_agents.contrib.store"
    label = "django_spec_agents_store"
    default_auto_field = "django.db.models.BigAutoField"
    verbose_name = "django-spec-agents stores"

    def ready(self) -> None:
        """Local imports, after the registry; one receiver per widget model keeps others fast."""
        from django_spec_agents.contrib.store.release_widget_attachments import (
            release_widget_attachments,
        )
        from django_spec_agents.widgets.abstract_widget import AbstractWidget

        for model in apps.get_models():
            if issubclass(model, AbstractWidget):
                post_delete.connect(
                    release_widget_attachments,
                    sender=model,
                    dispatch_uid=f"django_spec_agents_store:{model._meta.label_lower}",
                )
