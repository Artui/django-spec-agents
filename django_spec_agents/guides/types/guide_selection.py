from __future__ import annotations

from dataclasses import dataclass

from django_spec_agents.guides.types.guide import Guide
from django_spec_agents.guides.types.withheld_guide import WithheldGuide


@dataclass(frozen=True)
class GuideSelection:
    """What a run offers: guides loaded into the instructions, the deferred rest, and each guide
    it withholds with the reason, all in declared order."""

    loaded: tuple[Guide, ...]
    catalog: tuple[Guide, ...]
    withheld: tuple[WithheldGuide, ...] = ()
