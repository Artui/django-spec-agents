from __future__ import annotations

from dataclasses import dataclass

from django_spec_agents.guides.types.guide import Guide
from django_spec_agents.guides.types.withheld_reason import WithheldReason


@dataclass(frozen=True)
class WithheldGuide:
    """A guide a run does not offer, and why; `missing_tools` names the tools it lacks, in the
    guide's order, when the reason is `MISSING_TOOLS`."""

    guide: Guide
    reason: WithheldReason
    missing_tools: tuple[str, ...] = ()
