from __future__ import annotations

from typing import Any

from pydantic_ai.capabilities import AbstractCapability

from django_spec_agents.guides.types.guide import Guide
from django_spec_agents.guides.utils import render_guide


class GuideCapability(AbstractCapability[Any]):
    """One guide as a deferred capability with no tools: only its id and description show until
    the model loads it, and then its body is an operator instruction, never a grant."""

    def __init__(self, guide: Guide) -> None:
        self.id = guide.name
        self.description = guide.description.replace("\n", "\n  ")
        self.defer_loading = True
        self.instructions = render_guide(guide)

    def get_instructions(self) -> str:
        return self.instructions
