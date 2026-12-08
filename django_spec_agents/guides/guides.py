from __future__ import annotations

from collections.abc import Callable, Collection, Iterable
from typing import Any

from django.http import HttpRequest
from pydantic_ai import RunContext
from pydantic_ai.capabilities import AbstractCapability, CombinedCapability

from django_spec_agents.guides.guide_capability import GuideCapability
from django_spec_agents.guides.select_guides import select_guides
from django_spec_agents.guides.types.default_guide_budget import DEFAULT_GUIDE_BUDGET
from django_spec_agents.guides.types.guide import Guide
from django_spec_agents.guides.types.guide_selection import GuideSelection
from django_spec_agents.guides.utils import render_guide, require_unique_names


class Guides(AbstractCapability[Any]):
    """The guides one run offers, one deferred capability each: pass it in a run's
    `capabilities=` and put `loaded_instructions()` in its instructions.

    `tool_names` is every tool name the run has, which a capability cannot read for itself;
    `None` withholds every guide naming a tool. `route` is the route id the caller is on, or
    `None` when no route is claimed. `visible(request, guide)` returning false withholds a
    guide from the caller. The selection is made once, here, by `select_guides`.

    Raises:
        InvalidGuideError: when two guides share a name.
    """

    def __init__(
        self,
        guides: Iterable[Guide],
        request: HttpRequest,
        *,
        tool_names: Collection[str] | None,
        route: str | None = None,
        visible: Callable[[HttpRequest, Guide], bool] | None = None,
        budget: int = DEFAULT_GUIDE_BUDGET,
    ) -> None:
        self.request = request
        shown = [
            guide
            for guide in require_unique_names(guides)
            if visible is None or visible(request, guide)
        ]
        self.selection: GuideSelection = select_guides(
            shown, tool_names=tool_names, route=route, budget=budget
        )

    async def for_run(self, ctx: RunContext[Any]) -> AbstractCapability[Any]:
        """One deferred capability per offered guide that is not loaded."""
        catalog = [GuideCapability(guide) for guide in self.selection.catalog]
        return CombinedCapability(catalog) if catalog else self

    def loaded_instructions(self) -> str:
        """The auto-loaded guides' text, in declared order; empty when none loads."""
        return "\n\n".join(render_guide(guide) for guide in self.selection.loaded)
