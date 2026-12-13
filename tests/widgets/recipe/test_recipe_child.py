from __future__ import annotations

import io
import json
import pathlib
import resource
import runpy
import sys
from types import SimpleNamespace
from typing import Any

import pytest
from jsonata.tokenizer import Tokenizer

from django_spec_agents.widgets import recipe

CHILD = pathlib.Path(recipe.__file__).with_name("recipe_child.py")
OPEN = (resource.RLIM_INFINITY, resource.RLIM_INFINITY)


class Run:
    """The child's code run in this process, where coverage sees it, with no limit applied."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self._patch = monkeypatch
        self.limits: dict[int, tuple[int, int]] = {}
        self.ceiling = OPEN
        recursion = sys.getrecursionlimit()
        self._patch.setattr(resource, "getrlimit", lambda kind: self.ceiling)
        self._patch.setattr(resource, "setrlimit", self.limits.__setitem__)
        self._patch.setattr(Tokenizer, "create", Tokenizer.create)
        import jsonata  # noqa: F401

        sys.setrecursionlimit(recursion)

    def __call__(self, *exprs: str, results: Any = None, params: Any = None) -> list[Any]:
        calls = {"e": json.dumps(results)}
        job = {"results": calls, "params": params or {}, "paths": [[["e"], e] for e in exprs]}
        output = io.BytesIO()
        stdin = SimpleNamespace(buffer=io.BytesIO(json.dumps(job).encode()))
        self._patch.setattr(sys, "stdin", stdin)
        self._patch.setattr(sys, "stdout", SimpleNamespace(buffer=output))
        runpy.run_path(str(CHILD), run_name="__main__")
        ready, *lines, end = output.getvalue().split(b"\n")
        assert (ready, end) == (b"ready", b"")
        return [json.loads(line.decode("utf-8", "surrogatepass")) for line in lines]


@pytest.fixture
def run(monkeypatch: pytest.MonkeyPatch) -> Run:
    return Run(monkeypatch)


def test_importing_the_child_runs_nothing(run: Run) -> None:
    runpy.run_path(str(CHILD), run_name="recipe_child")

    assert run.limits == {}


@pytest.mark.parametrize(("platform", "capped"), [("linux", True), ("darwin", False)])
def test_the_limits_are_set_and_only_macos_goes_without_the_memory_one(
    run: Run, monkeypatch: pytest.MonkeyPatch, platform: str, capped: bool
) -> None:
    monkeypatch.setattr(sys, "platform", platform)

    run()

    memory = {resource.RLIMIT_AS: (256 << 20, 256 << 20)} if capped else {}
    assert run.limits == {
        resource.RLIMIT_CORE: (0, 0),
        resource.RLIMIT_CPU: (2, 3),
        **memory,
    }


def test_a_lower_limit_of_the_hosts_is_kept(run: Run) -> None:
    run.ceiling = (1, 1)

    run()

    assert run.limits[resource.RLIMIT_CPU] == (1, 1)


@pytest.mark.parametrize(
    ("expr", "value"),
    [
        ("null", None),
        ("{'a': null, 'b': [null, 1.5]}", {"a": None, "b": [None, 1.5]}),
        ("[1..3]", [1, 2, 3]),
        ("calls.e", [{"id": 1, "note": "\ud800é\n "}]),
        ("$params.today", "2026-12-10"),
        ("'$now' & `$eval`", "$now"),
    ],
)
def test_an_answer_is_plain_json(run: Run, expr: str, value: Any) -> None:
    rows = [{"id": 1, "note": "\ud800é\n "}]

    assert run(expr, results=rows, params={"today": "2026-12-10"}) == [{"value": value}]


@pytest.mark.parametrize(
    ("expr", "code", "words"),
    [
        ("missing", "no_value", "nothing"),
        ("$sum(", "failed", "before end of expression"),
        ("$sum", "failed", "not JSON serializable"),
        ("$error('mine')", "failed", "mine"),
        ("( $f := function($n){ 1 + $f($n + 1) }; $f(0) )", "too_deep", "recursion"),
        ("$pad('x', 65535)", "output_too_large", "65537 bytes"),
        ("$pad('x', 32768, 'é')", "output_too_large", "bytes"),
        ("$now()", "refused_function", "$now may not be used"),
        ("$millis()", "refused_function", "$millis may not be used"),
        ("$random()", "refused_function", "$random may not be used"),
        ("$eval('1')", "refused_function", "$eval may not be used"),
        ("( $f := $now; 1 )", "refused_function", "$now may not be used"),
        ("true ? 1 : $random()", "refused_function", "$random may not be used"),
        ("[1].{'a': function(){ $millis() }}.b", "refused_function", "$millis"),
    ],
)
def test_a_path_that_fails_says_why_in_a_code(run: Run, expr: str, code: str, words: str) -> None:
    [answer] = run(expr)

    assert answer["error"] == code
    assert words in answer["message"]


def test_an_answer_at_the_size_limit_is_kept(run: Run) -> None:
    assert run("$pad('x', 65534)") == [{"value": "x" + " " * 65533}]


@pytest.mark.parametrize(
    ("answer", "code"), [(float("inf"), "non_finite"), (float("nan"), "non_finite")]
)
def test_a_number_json_cannot_hold_fails(
    run: Run, monkeypatch: pytest.MonkeyPatch, answer: float, code: str
) -> None:
    monkeypatch.setattr("jsonata.Jsonata.evaluate", lambda *args: {"a": [answer]})

    assert run("1")[0]["error"] == code


def test_running_out_of_memory_is_an_answer(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    def evaluate(*args: Any) -> Any:
        raise MemoryError

    monkeypatch.setattr("jsonata.Jsonata.evaluate", evaluate)

    assert run("1")[0]["error"] == "out_of_memory"


def test_a_group_over_no_rows_leaves_the_next_path_its_own_copy(run: Run) -> None:
    group = "calls.e.items{day: $sum([hours])}"
    rest = ("[calls.e.items.{'t': title ?? null}]", "$count(calls.e.items)")

    first = run(group, *rest, results={"items": []})
    last = run(*rest, group, results={"items": []})

    assert first == [{"value": {}}, {"value": []}, {"value": 0}]
    assert last == [{"value": []}, {"value": 0}, {"value": {}}]
