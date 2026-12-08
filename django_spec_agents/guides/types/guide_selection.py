from __future__ import annotations

from dataclasses import dataclass

from django_spec_agents.guides.types.guide import Guide


@dataclass(frozen=True)
class GuideSelection:
    """What `select_guides` offers: guides loaded into the instructions and the deferred rest."""

    loaded: tuple[Guide, ...]
    catalog: tuple[Guide, ...]
