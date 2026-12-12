from __future__ import annotations

import json
import pathlib
from typing import Any

import pytest

from django_spec_agents.widgets.recipe import RecipeBounds, RecipeError, lint_expression, same_value
from django_spec_agents.widgets.recipe.check_expression import check_expression
from django_spec_agents.widgets.recipe.evaluate_expression import evaluate_expression
from django_spec_agents.widgets.recipe.run_expression import run_expression

FIXTURES = pathlib.Path(__file__).resolve().parents[2] / "fixtures" / "recipe"
BOUNDS = RecipeBounds()


def _load(name: str) -> dict[str, Any]:
    return json.loads((FIXTURES / f"{name}.json").read_text())


def _cases(*names: str) -> list[Any]:
    return [
        pytest.param(case, fixture["inputs"][case["input"]], id=f"{name}: {case['name']}")
        for name in names
        for fixture in [_load(name)]
        for case in fixture["cases"]
    ]


@pytest.mark.parametrize(("case", "data"), _cases("widgets", "profile"))
def test_a_profile_expression_answers_what_jsonata_js_answers(
    case: dict[str, Any], data: dict[str, Any]
) -> None:
    parameters = case.get("params", {})

    value = evaluate_expression(case["expr"], data["calls"], parameters=parameters, bounds=BOUNDS)

    assert same_value(value, case["expected"]), value


@pytest.mark.parametrize(("case", "data"), _cases("hazards"))
def test_an_edge_outside_the_guards_answers_or_fails_as_in_jsonata_js(
    case: dict[str, Any], data: dict[str, Any]
) -> None:
    jsonata = check_expression(case["expr"], ()).jsonata
    assert jsonata is not None

    if "error" in case:
        with pytest.raises(RecipeError):
            run_expression(jsonata, data, parameters={}, bounds=BOUNDS)
    else:
        value = run_expression(jsonata, data, parameters={}, bounds=BOUNDS)
        assert same_value(value, case["expected"]), value


@pytest.mark.parametrize(
    "case", [pytest.param(case, id=case["name"]) for case in _load("profile")["refused"]]
)
def test_the_lint_refuses_what_the_profile_leaves_out(case: dict[str, Any]) -> None:
    issues = lint_expression(case["expr"], parameters=["since"])

    assert sorted({issue.rule.value for issue in issues}) == case["rules"]
