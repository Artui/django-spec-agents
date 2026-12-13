from __future__ import annotations

import datetime
from typing import Any

import pytest

from django_spec_agents.widgets.recipe import RecipeEvaluator, same_value
from tests.widgets.recipe.utils import load, recipe_of

WIDGETS = load("widgets")
FIRST = load("first_widgets")


def _answers(fixture: dict[str, Any], cases: list[dict[str, Any]], results: Any) -> list[Any]:
    """Each case's answer, its call ids and parameters those of the fixture."""
    answers = []
    for case in cases:
        recipe = recipe_of({"/path": case["expr"]}, case["calls"], fixture["parameters"])
        at = datetime.datetime.fromisoformat(fixture["at"])
        answers.append(RecipeEvaluator().evaluate(recipe, results, at=at)["/path"])
    return answers


@pytest.mark.parametrize("rows", ["none", "one", "many"])
@pytest.mark.parametrize("case", [pytest.param(c, id=c["path"]) for c in WIDGETS["cases"]])
def test_a_measured_path_answers_what_its_reference_does(case: dict[str, Any], rows: str) -> None:
    [outcome] = _answers(WIDGETS, [case], WIDGETS["inputs"][rows])

    assert outcome.error is None
    assert same_value(outcome.value, case["expected"][rows]), outcome.value


@pytest.mark.parametrize("case", [pytest.param(c, id=c["path"]) for c in FIRST["cases"]])
def test_a_path_of_the_first_measurement_still_answers(case: dict[str, Any]) -> None:
    [outcome] = _answers(FIRST, [case], FIRST["inputs"][case["input"]])

    assert outcome.error is None
    assert same_value(outcome.value, case["expected"]), outcome.value


def test_both_measurements_are_whole() -> None:
    assert (len(WIDGETS["cases"]), len(FIRST["cases"])) == (28, 16)
