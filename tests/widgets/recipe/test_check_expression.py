from __future__ import annotations

import time

import pytest

from django_spec_agents.widgets.recipe import lint_expression
from django_spec_agents.widgets.recipe.utils import alternatives_depth


def _rules(expr: str) -> set[str]:
    return {issue.rule.value for issue in lint_expression(expr)}


def test_an_issue_says_where_and_what_to_write() -> None:
    [issue] = lint_expression("{'ok': 1, 'hours': $sum(calls.e.hours)}")

    assert issue.rule == "empty"
    assert "$sum([ ... ])" in issue.message
    assert issue.position == 24


def test_issues_come_in_the_order_of_the_text() -> None:
    issues = lint_expression("[$now(), $eval('1'), calls.*]")

    assert [issue.rule.value for issue in issues] == ["function", "function", "construct"]
    assert [issue.position for issue in issues] == sorted(issue.position for issue in issues)


@pytest.mark.parametrize(
    ("expr", "depth"),
    [
        ("a", 0),
        ("a ?? b ?? c", 1),
        ("a ?? (b ?? (c ?: d))", 1),
        ("{'a': (x ?? 0), 'b': (y ?? 0)}", 1),
        ("((a ?? b) ?: c) ?? d", 3),
        ("[a ?? b][0] ?? c", 2),
        ("a ?? b) ?? c", 1),
        # Brackets and operators inside a literal, a quoted name or a comment are text.
        ("(a ?? ')' & \")\" & `)` /* ) */) ?? b", 2),
        (r"('\') ?? ' & a) ?? b", 1),
    ],
)
def test_the_depth_of_alternatives_is_read_from_the_text(expr: str, depth: int) -> None:
    assert alternatives_depth(expr) == depth


@pytest.mark.parametrize(
    "expr",
    [
        pytest.param("(" * 500 + "a" + " ?? a)" * 500, id="alternatives on the left"),
        pytest.param("(" * 500 + "a" + " ?: a)" * 500, id="defaults on the left"),
        pytest.param("(" * 400 + "a" + " ? a : a)" * 400, id="conditions on the left"),
        pytest.param("a??" * 1300 + "1", id="alternatives in a chain"),
        pytest.param("-" * 4000 + "1", id="signs"),
    ],
)
def test_a_hostile_expression_is_refused_in_bounded_time(expr: str) -> None:
    started = time.thread_time()

    assert "complexity" in _rules(expr)
    # Seconds of slack for a slow runner; unbounded, the first of these never ends.
    assert time.thread_time() - started < 10


def test_names_that_stand_for_each_other_do_not_multiply() -> None:
    steps = "".join(f"$a{n} := calls.on ? $a{n - 1} : $a{n - 1};" for n in range(1, 60))

    assert _rules(f"( $a0 := 1; {steps} $a59 )") == {"complexity"}


def test_a_name_bound_to_itself_is_read_once() -> None:
    assert _rules("( $a := 1; $a := $a ?? $a; $a )") == set()


def test_a_name_bound_to_a_function_is_no_answer_to_check() -> None:
    assert _rules("( $f := function() { calls.e[id = 1] }; $f )") == {"singleton"}
    assert _rules("( $f := function() { 1 }; $f )") == set()


# The last three die in the parser with a bare Python error instead of its own.
@pytest.mark.parametrize("expr", ["", "(", "'open", "a[", "1e999", "a.", "!", "/", "~"])
def test_a_text_that_does_not_parse_is_a_syntax_issue(expr: str) -> None:
    assert _rules(expr) == {"syntax"}
