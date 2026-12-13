from __future__ import annotations

from typing import Any

import pytest

from django_spec_agents.widgets.recipe import same_value


@pytest.mark.parametrize(
    ("left", "right", "same"),
    [
        (8, 8.0, True),
        (0.1 + 0.2, 0.3, True),
        (3.8000000000000003, 3.8, True),
        (0.3, 0.301, False),
        (1, True, False),
        (0, False, False),
        (True, True, True),
        (None, None, True),
        (None, 0, False),
        ("8", 8, False),
        ("a", "a", True),
        # Ids past a float's own precision for a tolerance.
        (9007199254740991, 9007199254740990, False),
        (10**18, 10**18 + 1, False),
        (3, 3.0000000000000004, True),
        (10**400, 10**400, True),
        (10**400, 0.5, False),
        ([1, 2], [1.0, 2], True),
        ([1, 2], [2, 1], False),
        ([1], [1, 2], False),
        ([1], 1, False),
        ({"a": 1, "b": 2}, {"b": 2.0, "a": 1}, True),
        ({"a": 1}, {"a": 2}, False),
        ({"a": None}, {}, False),
        ({"a": 1}, ["a"], False),
    ],
)
def test_values_are_compared_as_json(left: Any, right: Any, same: bool) -> None:
    assert same_value(left, right) is same
    assert same_value(right, left) is same
