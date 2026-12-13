from __future__ import annotations

from typing import Any

import pytest

from django_spec_agents.widgets.recipe.utils import check_disjoint
from django_spec_agents.widgets.uncovered_pointers import uncovered_pointers


@pytest.mark.parametrize(
    ("data", "pointers", "uncovered"),
    [
        ({"a": 1, "b": 2}, [""], []),
        ({"a": 1, "b": 2}, ["/"], []),
        ({"a": 1, "b": 2}, [], [""]),
        ({"a": 1, "b": 2}, ["/a"], ["/b"]),
        ({"a": 1, "b": 2}, ["/a", "/b"], []),
        ({"a": {"x": 1, "y": {"z": 2}}}, ["/a/x"], ["/a/y"]),
        ({"a": {"x": 1, "y": {"z": 2}}}, ["/a"], []),
        ({"rows": [{"n": 1}, {"n": 2}]}, ["/rows/0"], ["/rows/1"]),
        ({"rows": [{"n": 1, "m": 3}]}, ["/rows/0/n"], ["/rows/0/m"]),
        ({"rows": [1]}, ["/rows/00"], ["/rows/0"]),
        ({"a": 1, "rows": [], "notes": {}, "none": None}, ["/a"], ["/none", "/notes", "/rows"]),
        ({"a/b": 1, "c~d": 2, "~1": 3, "e": 4}, ["/e"], ["/a~1b", "/c~0d", "/~01"]),
        ({"a/b": 1, "c~d": 2, "~1": 3}, ["/a~1b", "/c~0d", "/~01"], []),
        ({"a": 1}, ["/gone"], ["/a"]),
        ({"a": 1}, ["/a/b"], ["/a"]),
        ({"a": 1, "aa": 2}, ["/a"], ["/aa"]),
        ({"": 1, "a": 2}, ["/a"], [""]),
        ({"a": {"": 1, "b": 2}}, ["/a/b"], ["/a/"]),
        ({}, [], [""]),
        ({}, ["/a"], [""]),
        (None, [""], []),
    ],
)
def test_every_value_under_no_pointer_is_named(
    data: Any, pointers: list[str], uncovered: list[str]
) -> None:
    assert uncovered_pointers(data, pointers) == uncovered


@pytest.mark.parametrize("pointers", [["/a", "/a"], ["/a", "/a/x"], ["", "/a"], ["a"]])
def test_a_pointer_that_repeats_nests_or_is_malformed_is_refused(pointers: list[str]) -> None:
    with pytest.raises(ValueError, match="pointer"):
        uncovered_pointers({"a": {"x": 1}}, pointers)


def test_the_pointers_and_the_answers_cover_every_value_exactly_once() -> None:
    data = {"a": {"x": [1, {"k": 2}], "y": None}, "b/c": [[], {}], "d": "text"}
    pointers = ["/a/x/1/k", "/b~1c/0"]
    rest = uncovered_pointers(data, pointers)

    assert rest == ["/a/x/0", "/a/y", "/b~1c/1", "/d"]
    check_disjoint([*pointers, *rest])
    assert uncovered_pointers(data, [*pointers, *rest]) == []


def test_data_deeper_than_the_interpreters_stack_is_walked() -> None:
    depth = 1_500
    data: Any = {"leaf": 1, "other": 2}
    for _ in range(depth):
        data = {"n": data}

    assert uncovered_pointers(data, ["/n" * depth + "/leaf"]) == ["/n" * depth + "/other"]
