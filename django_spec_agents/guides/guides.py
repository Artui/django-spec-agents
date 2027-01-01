from __future__ import annotations

from collections.abc import Callable, Collection, Iterable
from dataclasses import replace
from typing import Any

from django.http import HttpRequest
from pydantic_ai import RunContext
from pydantic_ai.capabilities import AbstractCapability, CombinedCapability

from django_spec_agents.guides.guide_capability import GuideCapability
from django_spec_agents.guides.select_guides import select_guides
from django_spec_agents.guides.types.default_guide_budget import DEFAULT_GUIDE_BUDGET
from django_spec_agents.guides.types.guide import Guide
from django_spec_agents.guides.types.guide_selection import GuideSelection
from django_spec_agents.guides.types.withheld_guide import WithheldGuide
from django_spec_agents.guides.types.withheld_reason import WithheldReason
from django_spec_agents.guides.utils import render_guide, require_unique_names
from django_spec_agents.utils import sync_answer


class Guides(AbstractCapability[Any]):
    """The guides one run offers, one deferred capability each: pass it in a run's
    `capabilities=` and put `loaded_instructions()` in its instructions.

    `tool_names` is every tool name the run has, which a capability cannot read for itself;
    `None` withholds every guide naming a tool. `route` is the route id the caller is on, or
    `None` when no route is claimed. `visible(request, guide)` returning false withholds a
    guide from the caller, kept or not. `kept` names the guides this thread already loaded
    through `load_capability`; read from history by the caller, they stay offered across a
    route change (see `select_guides`). The selection is made once, here, by `select_guides`, and
    `selection.withheld` names every guide the run does not offer with its reason, `NOT_VISIBLE`
    included, in declared order.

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
        kept: Collection[str] = (),
    ) -> None:
        self.request = request
        declared = require_unique_names(guides)
        hidden = {
            guide.name
            for guide in declared
            if visible is not None and not sync_answer(visible(request, guide))
        }
        shown = [guide for guide in declared if guide.name not in hidden]
        selection = select_guides(
            shown, tool_names=tool_names, route=route, budget=budget, kept=kept
        )
        reasons = {withheld.guide.name: withheld for withheld in selection.withheld}
        withheld = tuple(
            reasons.get(guide.name) or WithheldGuide(guide, WithheldReason.NOT_VISIBLE)
            for guide in declared
            if guide.name in reasons or guide.name in hidden
        )
        self.selection: GuideSelection = replace(selection, withheld=withheld)

    async def for_run(self, ctx: RunContext[Any]) -> AbstractCapability[Any]:
        """One deferred capability per offered guide that is not loaded."""
        catalog = [GuideCapability(guide) for guide in self.selection.catalog]
        return CombinedCapability(catalog) if catalog else self

    def loaded_instructions(self) -> str:
        """The auto-loaded guides' text, in declared order; empty when none loads."""
        return "\n\n".join(render_guide(guide) for guide in self.selection.loaded)
