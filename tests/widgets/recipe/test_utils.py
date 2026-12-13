from __future__ import annotations

from django_spec_agents.widgets.recipe.utils import emptied_results


def test_emptied_results_empties_each_outermost_list_and_keeps_the_rest() -> None:
    results = {"a": [1, 2], "b": {"rows": [{"x": [3]}], "n": 1}, "c": None, "d": "text"}
    assert emptied_results(results) == {"a": [], "b": {"rows": [], "n": 1}, "c": None, "d": "text"}
