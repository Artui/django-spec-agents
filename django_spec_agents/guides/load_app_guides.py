from __future__ import annotations

from pathlib import Path

from django.apps import apps

from django_spec_agents.guides.load_guides import load_guides
from django_spec_agents.guides.types.guide import Guide
from django_spec_agents.guides.utils import require_unique_names


def load_app_guides() -> tuple[Guide, ...]:
    """Every installed app's `guides/` directory through `load_guides`, in `INSTALLED_APPS` order.

    Raises:
        InvalidGuideError: as `load_guides` does, or when two apps ship a guide of one name.
    """
    return require_unique_names(
        guide for app in apps.get_app_configs() for guide in load_guides(Path(app.path) / "guides")
    )
