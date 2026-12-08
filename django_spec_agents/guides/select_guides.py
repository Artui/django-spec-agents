from __future__ import annotations

from collections.abc import Collection, Iterable

from django_spec_agents.guides.types.default_guide_budget import DEFAULT_GUIDE_BUDGET
from django_spec_agents.guides.types.guide import Guide
from django_spec_agents.guides.types.guide_selection import GuideSelection
from django_spec_agents.guides.types.withheld_guide import WithheldGuide
from django_spec_agents.guides.types.withheld_reason import WithheldReason
from django_spec_agents.guides.utils import render_guide, route_matches


def select_guides(
    guides: Iterable[Guide],
    *,
    tool_names: Collection[str] | None,
    route: str | None = None,
    budget: int = DEFAULT_GUIDE_BUDGET,
    kept: Collection[str] = (),
) -> GuideSelection:
    """Which guides a run offers, and which of them it loads.

    A guide naming a tool missing from `tool_names` is withheld, and with `tool_names=None`
    every guide naming a tool is. With a `route`, a routed guide none of whose routes match is
    withheld, unless `kept` names it. With no `route`, routed guides go to the catalog and none
    loads. The route-matched auto-load guides are walked in order: each whose rendered text fits
    what is left of `budget` (characters) loads, and each that does not goes to the catalog. A
    loaded guide is not in the catalog.

    `kept` names the guides the thread already loaded through `load_capability`. A kept guide
    skips the route check only, and goes to the catalog, never to `loaded`, so pydantic-ai keeps
    its loaded text in effect. Each withheld guide is in `withheld` with its reason, a missing
    tool before a route miss.

    Raises:
        TypeError: `kept` is one string, whose `in` would match a guide name by substring.
    """
    if isinstance(kept, str):
        raise TypeError("`kept` is a collection of guide names, not one string.")
    available = None if tool_names is None else set(tool_names)
    loaded: list[Guide] = []
    catalog: list[Guide] = []
    withheld: list[WithheldGuide] = []
    left = budget
    for guide in guides:
        missing = tuple(n for n in guide.tools if available is None or n not in available)
        if missing:
            withheld.append(WithheldGuide(guide, WithheldReason.MISSING_TOOLS, missing))
            continue
        matched = route is not None and any(route_matches(p, route) for p in guide.routes)
        if guide.routes and route is not None and not matched and guide.name not in kept:
            withheld.append(WithheldGuide(guide, WithheldReason.ROUTE))
            continue
        size = len(render_guide(guide))
        if guide.auto_load and matched and guide.name not in kept and size <= left:
            loaded.append(guide)
            left -= size
        else:
            catalog.append(guide)
    return GuideSelection(loaded=tuple(loaded), catalog=tuple(catalog), withheld=tuple(withheld))
