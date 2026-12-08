from __future__ import annotations

from typing import Any

import pytest

from django_spec_agents.guides import Guide, WithheldGuide, WithheldReason, select_guides
from django_spec_agents.guides.utils import render_guide


def _guide(name: str, **fields: Any) -> Guide:
    return Guide(name=name, description=f"Use {name}.", body=f"{name} body", **fields)


def _names(guides: tuple[Guide, ...]) -> list[str]:
    return [guide.name for guide in guides]


def test_a_guide_naming_a_tool_the_run_lacks_is_withheld() -> None:
    guides = [_guide("has", tools=("a",)), _guide("lacks", tools=("a", "b")), _guide("none")]

    selection = select_guides(guides, tool_names={"a"})

    assert _names(selection.catalog) == ["has", "none"]


def test_with_no_tool_names_every_guide_naming_a_tool_is_withheld() -> None:
    selection = select_guides([_guide("tooled", tools=("a",)), _guide("plain")], tool_names=None)

    assert _names(selection.catalog) == ["plain"]


def test_a_route_mismatch_withholds_and_an_unrouted_guide_is_offered_everywhere() -> None:
    guides = [_guide("week", routes=("*.week",)), _guide("day", routes=("day",)), _guide("any")]

    selection = select_guides(guides, tool_names=(), route="agenda.week")

    assert _names(selection.catalog) == ["week", "any"]


def test_a_star_stands_for_one_whole_segment() -> None:
    guides = [_guide("list", routes=("*.*.changelist",), auto_load=True)]

    assert _names(select_guides(guides, tool_names=(), route="admin.auth.changelist").loaded)
    assert not select_guides(guides, tool_names=(), route="admin.auth.user.changelist").catalog


def test_with_no_route_claim_routed_guides_are_offered_and_none_loads() -> None:
    guides = [_guide("week", routes=("agenda",), auto_load=True), _guide("any")]

    selection = select_guides(guides, tool_names=())

    assert selection.loaded == ()
    assert _names(selection.catalog) == ["week", "any"]


def test_a_matched_auto_load_guide_loads_and_leaves_the_catalog() -> None:
    guides = [
        _guide("auto", routes=("agenda",), auto_load=True),
        _guide("deferred", routes=("agenda",)),
    ]

    selection = select_guides(guides, tool_names=(), route="agenda")

    assert _names(selection.loaded) == ["auto"]
    assert _names(selection.catalog) == ["deferred"]


def test_over_budget_sends_whole_guides_to_the_catalog_in_declared_order() -> None:
    first, big, small = (
        _guide("first", routes=("agenda",), auto_load=True),
        Guide("big", "Use big.", "x" * 50, routes=("agenda",), auto_load=True),
        _guide("small", routes=("agenda",), auto_load=True),
    )
    budget = len(render_guide(first)) + len(render_guide(small))

    selection = select_guides([first, big, small], tool_names=(), route="agenda", budget=budget)

    assert _names(selection.loaded) == ["first", "small"]
    assert _names(selection.catalog) == ["big"]


def test_the_budget_is_spent_across_the_guides_it_loads() -> None:
    guides = [_guide(name, routes=("agenda",), auto_load=True) for name in ("g1", "g2", "g3")]
    budget = 2 * len(render_guide(guides[0]))

    selection = select_guides(guides, tool_names=(), route="agenda", budget=budget)

    assert _names(selection.loaded) == ["g1", "g2"]
    assert _names(selection.catalog) == ["g3"]


def test_a_route_that_extends_a_pattern_does_not_match_it() -> None:
    guides = [_guide("g", routes=("agenda",), auto_load=True)]

    selection = select_guides(guides, tool_names=(), route="agenda.week")

    assert (selection.loaded, selection.catalog) == ((), ())
    assert [w.reason for w in selection.withheld] == [WithheldReason.ROUTE]


def test_each_withheld_guide_is_named_with_its_reason_in_declared_order() -> None:
    guides = [
        _guide("off-route", routes=("day",)),
        _guide("lacks", tools=("a", "b", "c")),
        _guide("both", tools=("b",), routes=("day",)),
        _guide("offered"),
    ]

    selection = select_guides(guides, tool_names={"a"}, route="week")

    assert selection.withheld == (
        WithheldGuide(guides[0], WithheldReason.ROUTE),
        WithheldGuide(guides[1], WithheldReason.MISSING_TOOLS, missing_tools=("b", "c")),
        WithheldGuide(guides[2], WithheldReason.MISSING_TOOLS, missing_tools=("b",)),
    )
    assert _names(selection.catalog) == ["offered"]


def test_with_no_tool_names_a_withheld_guide_misses_every_tool_it_names() -> None:
    selection = select_guides([_guide("tooled", tools=("a", "b"))], tool_names=None)

    assert [(w.reason, w.missing_tools) for w in selection.withheld] == [
        (WithheldReason.MISSING_TOOLS, ("a", "b"))
    ]


def test_a_guide_over_budget_goes_to_the_catalog_and_is_not_withheld() -> None:
    big = _guide("big", routes=("week",), auto_load=True)

    selection = select_guides([big], tool_names=(), route="week", budget=1)

    assert (_names(selection.catalog), selection.withheld) == (["big"], ())


def test_a_kept_guide_is_offered_on_a_route_it_does_not_match_and_never_loads() -> None:
    guides = [
        _guide("kept", routes=("day",), auto_load=True),
        _guide("kept-here", routes=("week",), auto_load=True),
        _guide("dropped", routes=("day",)),
    ]

    selection = select_guides(guides, tool_names=(), route="week", kept=["kept", "kept-here"])

    assert _names(selection.catalog) == ["kept", "kept-here"]
    assert selection.loaded == ()
    assert [(w.guide.name, w.reason) for w in selection.withheld] == [
        ("dropped", WithheldReason.ROUTE)
    ]


def test_a_kept_guide_missing_a_tool_is_still_withheld() -> None:
    guide = _guide("kept", routes=("day",), tools=("move_slot",))

    selection = select_guides([guide], tool_names=(), route="week", kept=["kept"])

    assert selection.withheld == (
        WithheldGuide(guide, WithheldReason.MISSING_TOOLS, missing_tools=("move_slot",)),
    )


def test_kept_as_one_string_is_refused_rather_than_matched_by_substring() -> None:
    with pytest.raises(TypeError, match="collection of guide names"):
        select_guides([_guide("wee", routes=("day",))], tool_names=(), route="week", kept="weekly")
