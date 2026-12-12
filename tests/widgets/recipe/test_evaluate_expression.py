from __future__ import annotations

from typing import Any

import pytest

from django_spec_agents.widgets.recipe import RecipeBounds, RecipeError, RecipeErrorCode
from django_spec_agents.widgets.recipe.check_expression import check_expression
from django_spec_agents.widgets.recipe.evaluate_expression import evaluate_expression
from django_spec_agents.widgets.recipe.run_expression import run_expression

ROWS = [{"id": number, "name": f"row {number}"} for number in range(400)]


def _doubled(step: str, start: str = "'abcdefgh'") -> str:
    steps = [f"$a{n} := {step.replace('#', f'$a{n - 1}')}" for n in range(1, 60)]
    return f"( $a0 := {start}; {'; '.join(steps)}; [$a59] )"


def _failure(expr: str, calls: Any = None, **bounds: Any) -> RecipeErrorCode:
    with pytest.raises(RecipeError) as caught:
        evaluate_expression(
            expr, calls or {"e": ROWS}, parameters={}, bounds=RecipeBounds(**bounds)
        )
    return caught.value.code


@pytest.mark.parametrize(
    ("expr", "code"),
    [
        pytest.param("( $f := function($n) { $f($n) }; $f(1) )", "timeout", id="an endless loop"),
        pytest.param(
            "[calls.e.($row := $; $$.calls.e[id > $row.id].id)]", "timeout", id="a slow join"
        ),
        pytest.param("( $f := function($n) { 1 + $f($n) }; $f(1) )", "too_deep", id="recursion"),
        pytest.param("+".join(["1"] * 900), "too_deep", id="a long sum"),
        pytest.param("[1..999999999]", "too_many_items", id="a range"),
        pytest.param(_doubled("$append(#, #)", "[1]"), "too_many_items", id="a doubled list"),
        pytest.param("[$append([1..60], [1..60])]", "too_many_items", id="an append"),
        pytest.param(_doubled("# & #"), "value_too_large", id="a doubled text"),
        pytest.param(_doubled("{'a': #, 'b': #}"), "value_too_large", id="a doubled object"),
        pytest.param(_doubled("[[#], [#]]", "1"), "value_too_large", id="a nested list"),
        pytest.param("{'a': [calls.e.name], 'b': 1}", "output_too_large", id="a long answer"),
    ],
)
def test_a_bound_stops_an_evaluation(expr: str, code: str) -> None:
    items = 100 if code == "too_many_items" else 10_000

    assert _failure(expr, cpu_seconds=0.2, items=items, output_bytes=2_000) == code


def test_the_bounds_are_held_at_their_edge() -> None:
    def run(expr: str, **bounds: Any) -> Any:
        return evaluate_expression(expr, {}, parameters={}, bounds=RecipeBounds(**bounds))

    assert run("'four'", output_bytes=6) == "four"
    assert _failure("'four'", output_bytes=5) == "output_too_large"
    assert run("'four'", value_size=5) == "four"
    assert _failure("'four'", value_size=4) == "value_too_large"
    assert run("{'four': 1}", value_size=6) == {"four": 1}
    assert _failure("{'four': 1}", value_size=5) == "value_too_large"
    assert run("1", depth=1) == 1
    assert _failure("1 + 1", depth=1) == "too_deep"
    nested = check_expression("calls", ()).jsonata
    assert nested is not None
    data = {"calls": [[[1]]]}
    assert run_expression(nested, data, parameters={}, bounds=RecipeBounds(depth=3)) == [[[1]]]
    with pytest.raises(RecipeError) as caught:
        run_expression(nested, data, parameters={}, bounds=RecipeBounds(depth=2))
    assert caught.value.code == "too_deep"
    assert run("{'a': 1, 'b': 2}", items=2) == {"a": 1, "b": 2}
    assert _failure("{'a': 1, 'b': 2}", items=1) == "too_many_items"


@pytest.mark.parametrize(
    ("expr", "code"),
    [
        ("calls.missing", "no_value"),
        ("$power(10, 400)", "non_finite"),
        ("1e308 * 10 * 10", "non_finite"),
        ("1 < 'a'", "failed"),
        ("function() { 1 }", "not_data"),
        ("$now()", "profile"),
        ("[1", "profile"),
        ("{'name': calls.e.name}", "collapsed_list"),
    ],
)
def test_a_path_with_no_json_answer_fails(expr: str, code: str) -> None:
    assert _failure(expr) == code


def test_a_step_that_reads_one_value_may_not_read_a_list() -> None:
    expr = "{'name': calls.e.name}"

    one = evaluate_expression(expr, {"e": {"name": "a"}}, parameters={}, bounds=RecipeBounds())
    assert one == {"name": "a"}
    # A list of one is what would answer as the bare value does, until a second row comes.
    assert _failure(expr, {"e": [{"name": "a"}]}) == "collapsed_list"


def test_prose_is_shown_whole_or_not_at_all() -> None:
    calls = {"note": "2 bookings"}

    whole = evaluate_expression("calls.note", calls, parameters={}, bounds=RecipeBounds())
    assert whole == "2 bookings"
    assert _failure("{'note': calls.note}", calls) == "prose"
    assert _failure("calls.note & '!'", calls) == "prose"
    assert _failure("calls.(note)", calls) == "prose"


@pytest.mark.parametrize(
    ("data", "code"),
    [
        (float("inf"), "non_finite"),
        (float("nan"), "non_finite"),
        (object(), "not_data"),
    ],
)
def test_the_answer_is_copied_out_as_json_alone(data: object, code: str) -> None:
    jsonata = check_expression("[value]", ()).jsonata
    assert jsonata is not None

    with pytest.raises(RecipeError) as caught:
        run_expression(jsonata, {"value": data}, parameters={}, bounds=RecipeBounds())

    assert caught.value.code == code


def test_python_exceptions_from_a_built_in_are_typed() -> None:
    # A negative base to a fraction answers a complex number, which no later step expects.
    assert _failure("$round($power(-8, 0.5), 1)") in {"failed", "non_finite"}
    assert _failure("$fromMillis(1e300)") in {"failed", "non_finite"}
    jsonata = check_expression("5 % 0", ()).jsonata
    assert jsonata is not None
    with pytest.raises(RecipeError):
        run_expression(jsonata, {}, parameters={}, bounds=RecipeBounds())


def test_unbounded_nesting_is_typed_even_past_the_interpreters_own_limit() -> None:
    expr = "( $f := function($n) { 1 + $f($n) }; $f(1) )"

    assert _failure(expr, depth=10**9, cpu_seconds=60.0) == "too_deep"
