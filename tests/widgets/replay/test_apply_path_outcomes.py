from __future__ import annotations

import copy
from itertools import permutations
from typing import Any

import pytest

from django_spec_agents.widgets.apply_path_outcomes import apply_path_outcomes
from django_spec_agents.widgets.types.replay_result import ReplayResult
from django_spec_agents.widgets.types.replay_status import ReplayStatus

REFUSED = ReplayResult(ReplayStatus.REFUSED)


def _ok(value: Any) -> ReplayResult:
    return ReplayResult(ReplayStatus.OK, value)


@pytest.mark.parametrize("status", [s for s in ReplayStatus if s != ReplayStatus.OK])
def test_every_status_but_ok_empties_its_path_of_the_savers_data(status: ReplayStatus) -> None:
    saved = {"title": "Orders", "orders": [{"total": "saver"}], "count": 3}

    shown = apply_path_outcomes(saved, {"/orders": ReplayResult(status), "/count": _ok(1)})

    assert shown == {"title": "Orders", "count": 1}
    assert saved == {"title": "Orders", "orders": [{"total": "saver"}], "count": 3}


def test_an_array_item_is_emptied_in_place_so_the_others_keep_their_paths() -> None:
    outcomes = {"/rows/0": REFUSED, "/rows/2": _ok("viewer 2")}

    shown = apply_path_outcomes({"rows": ["saver 0", "kept", "saver 2"]}, outcomes)

    assert shown == {"rows": [None, "kept", "viewer 2"]}


def test_a_refusal_inside_an_array_item_empties_that_part_of_it_alone() -> None:
    saved = {"rows": [{"owner": "kept", "total": "saver"}, {"total": "kept"}]}

    shown = apply_path_outcomes(saved, {"/rows/0/total": REFUSED})

    assert shown == {"rows": [{"owner": "kept"}, {"total": "kept"}]}


def test_an_object_key_spelled_as_an_index_is_a_key() -> None:
    saved = {"years": {"0": "saver", "1": {"total": "saver"}, "2": "kept"}}

    shown = apply_path_outcomes(saved, {"/years/0": REFUSED, "/years/1/total": _ok(1)})

    assert shown == {"years": {"1": {"total": 1}, "2": "kept"}}


def test_a_pointers_escapes_are_read_in_the_rfcs_order() -> None:
    saved = {"a/b": "saver", "m~n": "saver", "~1": "saver", "/": "kept"}

    shown = apply_path_outcomes(saved, {"/a~1b": REFUSED, "/m~0n": REFUSED, "/~01": REFUSED})

    assert shown == {"/": "kept"}


@pytest.mark.parametrize("root", ["", "/"])
def test_both_spellings_of_the_root_reach_the_whole_model(root: str) -> None:
    assert apply_path_outcomes({"rows": ["saver"]}, {root: REFUSED}) == {}
    assert apply_path_outcomes({"rows": ["saver"]}, {root: _ok({"rows": []})}) == {"rows": []}


def _in_any_order(saved: Any, outcomes: dict[str, ReplayResult]) -> Any:
    """The one answer every order of `outcomes` gives."""
    answers = [apply_path_outcomes(saved, dict(p)) for p in permutations(outcomes.items())]
    assert all(answer == answers[0] for answer in answers)
    return answers[0]


def test_a_refusal_above_an_ok_path_leaves_nothing_below_it() -> None:
    saved = {"card": {"owner": "saver", "total": 9}}

    assert _in_any_order(saved, {"/card": REFUSED, "/card/total": _ok(1)}) == {}


def test_a_refusal_below_an_ok_path_empties_its_part_of_the_new_value() -> None:
    saved = {"card": {"owner": "saver", "total": 9}}
    fresh = {"owner": "viewer", "total": 1}

    shown = _in_any_order(saved, {"/card": _ok(fresh), "/card/total": REFUSED})

    assert shown == {"card": {"owner": "viewer"}}
    assert fresh == {"owner": "viewer", "total": 1}


def test_an_ok_path_below_another_is_written_over_it() -> None:
    outcomes = {"/card": _ok({"total": 1}), "/card/total": _ok(2), "": _ok({"card": 0})}

    assert _in_any_order({"card": {"total": "saver"}}, outcomes) == {"card": {"total": 2}}


def test_two_spellings_of_one_path_are_one_path_and_the_refusal_wins() -> None:
    assert _in_any_order({"rows": "saver"}, {"/rows": _ok(1), "rows": REFUSED}) == {}


def test_an_ok_path_the_data_lacks_is_made_as_objects() -> None:
    saved = {"card": "text", "rows": ["kept"]}

    shown = apply_path_outcomes(saved, {"/card/total/sum": _ok(1), "/new/0": _ok(2)})

    assert shown == {"card": {"total": {"sum": 1}}, "rows": ["kept"], "new": {"0": 2}}
    assert apply_path_outcomes(None, {"/total": _ok(1)}) == {"total": 1}


@pytest.mark.parametrize("outcome", [REFUSED, _ok("viewer")], ids=["refused", "ok"])
@pytest.mark.parametrize(
    "pointer", ["/rows/7", "/rows/2", "/rows/-", "/rows/01", "/rows/x/y", "/rows/7/y"]
)
def test_a_path_naming_no_array_item_touches_none(pointer: str, outcome: ReplayResult) -> None:
    saved = {"rows": ["kept", "kept"]}

    assert apply_path_outcomes(saved, {pointer: outcome}) == copy.deepcopy(saved)


@pytest.mark.parametrize(
    "pointer", ["/gone", "/title/deeper", "/gone/deeper", "/title/Orders", "/rows/kept"]
)
def test_a_refused_path_the_data_lacks_is_not_made(pointer: str) -> None:
    saved = {"title": "Orders", "rows": ["kept"]}

    assert apply_path_outcomes(saved, {pointer: REFUSED}) == copy.deepcopy(saved)
