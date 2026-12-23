from __future__ import annotations

import datetime
import json
import pathlib
import signal
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import pytest

from django_spec_agents.widgets.apply_path_outcomes import apply_path_outcomes
from django_spec_agents.widgets.recipe import PathOutcome, RecipeEvaluator, parse_recipe
from tests.widgets.recipe.utils import AT, recipe_of

ENDLESS = "( $f := function($n){ $f($n + 1) }; $f(0) )"


def _codes(outcomes: dict[str, PathOutcome]) -> dict[str, str | None]:
    return {path: o.error and o.error.code.value for path, o in outcomes.items()}


def _script(path: pathlib.Path, body: str) -> str:
    """A stand-in for the interpreter, which answers nothing the real child does not."""
    path.write_text(f"#!/bin/sh\n{body}\n")
    path.chmod(0o755)
    return str(path)


def test_paths_share_a_child_and_one_that_fails_does_so_alone() -> None:
    recipe = recipe_of({"/a": "calls.e.n", "/b": "$error('no')", "/c": "calls.e.n + 1"})

    outcomes = RecipeEvaluator().evaluate(recipe, {"e": {"n": 1}}, at=AT)

    assert _codes(outcomes) == {"/a": None, "/b": "failed", "/c": None}
    assert (outcomes["/a"].value, outcomes["/c"].value) == (1, 2)


def test_the_clock_answers_the_instant_given_so_two_runs_agree() -> None:
    recipe = recipe_of({"/now": "$now()", "/millis": "$millis()"})
    tokyo = datetime.timezone(datetime.timedelta(hours=9))
    at = datetime.datetime(2026, 12, 1, 8, 30, 0, 250_999, tzinfo=tokyo)

    first, second = (RecipeEvaluator().evaluate(recipe, {"e": []}, at=at) for _ in range(2))

    assert first["/now"].value == "2026-11-30T23:30:00.250Z"
    assert first["/millis"].value == 1_796_081_400_250
    assert first == second


def test_a_path_that_ends_the_child_takes_only_those_after_it() -> None:
    recipe = recipe_of({"/a": "1", "/b": ENDLESS, "/c": "2", "/d": "3"})
    evaluator = RecipeEvaluator(timeout=30)

    outcomes = evaluator.evaluate(recipe, {"e": []}, at=AT)

    assert _codes(outcomes) == {"/a": None, "/b": "timeout", "/c": "not_run", "/d": "not_run"}
    assert "CPU limit" in str(outcomes["/b"].error)
    # The same evaluator serves the next refresh.
    assert evaluator.evaluate(recipe_of({"/n": "1"}), {"e": []}, at=AT)["/n"].value == 1


def test_the_host_goes_on_while_a_child_burns_its_limit() -> None:
    recipe = recipe_of({"/b": ENDLESS})
    outcomes: list[Any] = []
    thread = threading.Thread(
        target=lambda: outcomes.append(RecipeEvaluator().evaluate(recipe, {"e": []}, at=AT))
    )
    thread.start()

    longest, last = 0.0, time.monotonic()
    while thread.is_alive():
        time.sleep(0.01)
        longest, last = max(longest, time.monotonic() - last), time.monotonic()

    assert _codes(outcomes[0]) == {"/b": "timeout"}
    assert longest < 1


def test_each_path_reads_its_own_calls_alone() -> None:
    document = {
        "format": "widget-recipe",
        "version": 1,
        "language": "jsonata-2",
        "timezone": "Europe/Budapest",
        "parameters": {"today": {"kind": "today"}},
        "calls": [{"id": call, "tool": call, "side": "server"} for call in ("rows", "page", "bad")],
        "paths": {
            "/ids": {"calls": ["rows"], "expr": "[calls.rows.id]"},
            "/other": {"calls": ["rows"], "expr": "calls.page.number"},
            "/gone": {"calls": ["rows", "page"], "expr": "calls.page.number"},
            "/bad": {"calls": ["bad"], "expr": "1"},
            "/today": {"calls": [], "expr": "$params.today"},
        },
    }
    results = {"rows": [{"id": 1}], "bad": float("nan")}

    outcomes = RecipeEvaluator().evaluate(
        parse_recipe(document), results, at=AT.replace(day=30, month=11, hour=23)
    )

    assert _codes(outcomes) == {
        "/ids": None,
        "/other": "no_value",
        "/gone": "missing_result",
        "/bad": "not_data",
        "/today": None,
    }
    assert (outcomes["/ids"].value, outcomes["/today"].value) == ([1], "2026-12-01")


def test_results_are_counted_together_in_bytes() -> None:
    recipe = recipe_of({"/n": "$length(calls.a)"}, ["a", "b"])
    evaluator = RecipeEvaluator()
    # Two bytes a letter and two for the quotes: exactly a megabyte with the other result.
    results = {"a": "é" * 499_998, "b": "x"}

    assert evaluator.evaluate(recipe, results | {"b": 0}, at=AT)["/n"].value == 499_998
    assert _codes(evaluator.evaluate(recipe, results | {"b": 10_000}, at=AT)) == {
        "/n": "results_too_large"
    }


def test_results_that_are_no_json_fail_the_paths_that_read_them() -> None:
    deep: list[Any] = []
    for _ in range(200_000):
        deep = [deep]
    results = {"deep": deep, "object": object(), "lone": "\ud800"}
    document = {
        "format": "widget-recipe",
        "version": 1,
        "language": "jsonata-2",
        "timezone": "UTC",
        "calls": [{"id": call, "tool": call, "side": "server"} for call in results],
        "paths": {f"/{c}": {"calls": [c], "expr": f"$length(calls.{c})"} for c in results},
    }

    # Python 3.14 nests as deep as the stack allows, and `make` raises the main thread's.
    usual = threading.stack_size(8 * 1024 * 1024)
    try:
        with ThreadPoolExecutor(1) as pool:
            evaluate = RecipeEvaluator().evaluate
            outcomes = pool.submit(evaluate, parse_recipe(document), results, at=AT).result()
    finally:
        threading.stack_size(usual)
    while deep:
        deep = deep.pop()

    assert _codes(outcomes) == {"/deep": "not_data", "/object": "not_data", "/lone": None}
    assert outcomes["/lone"].value == 1


def test_the_time_limit_is_five_seconds_with_the_wait_for_a_place(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    given: list[float] = []

    def run(*_: Any, timeout: float, **__: Any) -> Any:
        given.append(timeout)
        raise OSError

    evaluator = RecipeEvaluator()
    monkeypatch.setattr(subprocess, "run", run)
    evaluator.evaluate(recipe_of({"/a": "1"}), {"e": []}, at=AT)
    evaluator._slots.acquire()
    evaluator._slots.acquire()
    threading.Timer(0.5, evaluator._slots.release).start()
    evaluator.evaluate(recipe_of({"/a": "1"}), {"e": []}, at=AT)

    at_once, waited = given
    assert 4.9 < at_once <= 5
    assert waited < 4.6


def test_a_recipe_with_nothing_to_run_starts_no_child(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(subprocess, "run", None)

    assert RecipeEvaluator().evaluate(recipe_of({}), {}, at=AT) == {}
    assert _codes(RecipeEvaluator().evaluate(recipe_of({"/n": "1"}), {}, at=AT)) == {
        "/n": "missing_result"
    }


@pytest.mark.parametrize("body", ["exit 1", "echo no such module >&2; exit 1", "echo hello", None])
def test_every_path_is_unavailable_where_no_child_starts(
    tmp_path: pathlib.Path, body: str | None
) -> None:
    interpreter = str(tmp_path / "gone") if body is None else _script(tmp_path / "python", body)
    recipe = recipe_of({"/a": "1", "/b": "2"})

    outcomes = RecipeEvaluator(interpreter=interpreter).evaluate(recipe, {"e": []}, at=AT)

    assert _codes(outcomes) == {"/a": "unavailable", "/b": "unavailable"}
    if body and ">&2" in body:
        assert "no such module" in str(outcomes["/a"].error)


def test_a_platform_without_the_cpu_signal_is_unavailable_too(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delattr(signal, "SIGXCPU")
    evaluator = RecipeEvaluator(interpreter=_script(tmp_path / "python", "exit 1"))

    outcomes = evaluator.evaluate(recipe_of({"/a": "1"}), {"e": []}, at=AT)

    assert _codes(outcomes) == {"/a": "unavailable"}


@pytest.mark.parametrize("line", ["oops", "5", "{}", '"error"', '{"error": "other"}'])
def test_a_line_that_is_no_answer_fails_its_path_alone(tmp_path: pathlib.Path, line: str) -> None:
    body = f"""echo ready; echo '{line}'; echo '{{"value": 1}}'"""
    evaluator = RecipeEvaluator(interpreter=_script(tmp_path / "python", body))

    outcomes = evaluator.evaluate(recipe_of({"/a": "1", "/b": "2"}), {"e": []}, at=AT)

    assert _codes(outcomes) == {"/a": "failed", "/b": None}


def test_a_process_that_names_no_interpreter_is_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(sys, "executable", None)

    outcomes = RecipeEvaluator().evaluate(recipe_of({"/a": "1"}), {"e": []}, at=AT)

    assert _codes(outcomes) == {"/a": "unavailable"}


@pytest.mark.parametrize(
    ("body", "codes"),
    [
        ("exec sleep 30", ["unavailable"] * 3),
        ("echo ready; exec sleep 30", ["timeout", "not_run", "not_run"]),
        (
            """echo ready; echo '{"value": 1}'; printf '{"val'; exec sleep 30""",
            [None, "timeout", "not_run"],
        ),
    ],
)
def test_the_time_limit_keeps_what_was_answered(
    tmp_path: pathlib.Path, body: str, codes: list[str | None]
) -> None:
    evaluator = RecipeEvaluator(interpreter=_script(tmp_path / "python", body), timeout=1)
    started = time.monotonic()

    outcomes = evaluator.evaluate(recipe_of({"/a": "1", "/b": "2", "/c": "3"}), {"e": []}, at=AT)

    assert list(_codes(outcomes).values()) == codes
    assert time.monotonic() - started < 10


def test_a_child_killed_from_outside_is_a_failure(tmp_path: pathlib.Path) -> None:
    killed = _script(tmp_path / "python", "echo ready; kill -9 $$")

    outcomes = RecipeEvaluator(interpreter=killed).evaluate(
        recipe_of({"/a": "1", "/b": "2"}), {"e": []}, at=AT
    )

    assert _codes(outcomes) == {"/a": "failed", "/b": "not_run"}
    assert "-9" in str(outcomes["/a"].error)


def test_a_refresh_over_the_cap_waits_and_then_is_unavailable(tmp_path: pathlib.Path) -> None:
    """Two children hold both places; the third refresh gives up, and a later one is served."""
    release = tmp_path / "release"
    body = f"""echo >> {tmp_path}/started
while [ ! -e {release} ]; do sleep 0.05; done
echo ready; echo '{{"value": 1}}'"""
    evaluator = RecipeEvaluator(interpreter=_script(tmp_path / "python", body), timeout=30)
    impatient = RecipeEvaluator(interpreter=str(tmp_path / "python"), timeout=0.2)
    impatient._slots = evaluator._slots
    recipe = recipe_of({"/a": "1"})
    values: list[Any] = []
    threads = [
        threading.Thread(
            target=lambda: values.append(evaluator.evaluate(recipe, {"e": []}, at=AT)["/a"].value)
        )
        for _ in range(2)
    ]
    for thread in threads:
        thread.start()
    started = tmp_path / "started"
    while not started.exists() or len(started.read_text()) < 2:
        time.sleep(0.01)

    refused = impatient.evaluate(recipe, {"e": []}, at=AT)
    running = len(started.read_text())
    release.touch()
    for thread in threads:
        thread.join()

    assert "no child was free" in str(refused["/a"].error)
    assert _codes(refused) == {"/a": "unavailable"}
    assert running == 2
    assert values == [1, 1]
    assert evaluator.evaluate(recipe, {"e": []}, at=AT)["/a"].value == 1


def test_the_child_is_given_no_environment(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SECRET_KEY", "hidden")
    body = """echo ready; echo "{\\"value\\": \\"$SECRET_KEY|$1\\"}\""""
    evaluator = RecipeEvaluator(interpreter=_script(tmp_path / "python", body))

    assert evaluator.evaluate(recipe_of({"/a": "1"}), {"e": []}, at=AT)["/a"].value == "|-I"


def test_outcomes_fill_and_empty_a_widgets_data() -> None:
    recipe = recipe_of({"/rows": "[calls.e.id]", "/total": "missing"})
    outcomes = RecipeEvaluator().evaluate(recipe, {"e": [{"id": 1}]}, at=AT)
    away = RecipeEvaluator(interpreter="/nowhere/python").evaluate(recipe, {"e": []}, at=AT)

    results = {path: outcome.result for path, outcome in outcomes.items()}
    data = apply_path_outcomes({"title": "T", "rows": [7], "total": 7}, results)

    assert data == {"title": "T", "rows": [1]}
    assert [outcome.result.status.value for outcome in away.values()] == ["unavailable"] * 2
    assert results["/total"].status.value == "failed"


def test_the_package_never_loads_the_library_or_moves_the_recursion_limit() -> None:
    script = """
import json, sys
before = sys.getrecursionlimit()
import django_spec_agents.widgets.recipe as recipe
loaded = sorted(name for name in sys.modules if name.split(".")[0] == "jsonata")
print(json.dumps([loaded, sys.getrecursionlimit() == before, hasattr(recipe, "RecipeEvaluator")]))
"""
    done = subprocess.run([sys.executable, "-c", script], capture_output=True, check=True)

    assert json.loads(done.stdout) == [[], True, True]
