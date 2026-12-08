from __future__ import annotations

from collections.abc import Collection
from pathlib import Path

from django.apps import apps as app_registry

from django_spec_agents.guides.load_guides import load_guides
from django_spec_agents.guides.types.guide import Guide
from django_spec_agents.guides.utils import require_unique_names


def load_app_guides(apps: Collection[str] | None = None) -> tuple[Guide, ...]:
    """Installed apps' `guides/` directories through `load_guides`, in `INSTALLED_APPS` order.

    `apps` is the app labels to read, the recommended form: a third-party app that ships a
    `guides/*/SKILL.md` that is not a guide would otherwise fail at startup. `None` reads every
    installed app.

    Raises:
        LookupError: an app label in `apps` that is not installed, as `get_app_config` raises.
        InvalidGuideError: as `load_guides` does, or when two apps ship a guide of one name.
    """
    wanted = None if apps is None else {app_registry.get_app_config(label).label for label in apps}
    return require_unique_names(
        guide
        for app in app_registry.get_app_configs()
        if wanted is None or app.label in wanted
        for guide in load_guides(Path(app.path) / "guides")
    )
