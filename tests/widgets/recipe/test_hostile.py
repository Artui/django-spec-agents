from __future__ import annotations

import json
import os
import pathlib
import sys
from typing import Any

import pytest

from django_spec_agents.widgets.recipe import RecipeEvaluator
from tests.widgets.recipe.utils import AT, load, recipe_of

MEASURE = """#!{python} -I
import json, os, subprocess, sys
child = subprocess.Popen([sys.executable, *sys.argv[1:]])
_, status, usage = os.wait4(child.pid, 0)
with open(sys.argv[0] + ".json", "w") as report:
    json.dump({{"peak": usage.ru_maxrss * 1024, "cpu": usage.ru_utime + usage.ru_stime}}, report)
code = os.waitstatus_to_exitcode(status)
if code < 0:
    os.kill(os.getpid(), -code)
sys.exit(code)
"""


@pytest.fixture
def measure(tmp_path: pathlib.Path) -> pathlib.Path:
    script = tmp_path / "measure"
    script.write_text(MEASURE.format(python=sys.executable))
    script.chmod(0o755)
    return script


def _results(nested_rows: list[int] | None) -> dict[str, Any]:
    """A call of so many rows, each a number inside so many lists."""
    count, depth = nested_rows or (0, 0)
    rows: list[Any] = list(range(count))
    for _ in range(depth):
        rows = [[row] for row in rows]
    return {"r": rows}


@pytest.mark.skipif(sys.platform != "linux", reason="the memory limit holds on Linux alone")
@pytest.mark.parametrize(
    "case", [pytest.param(case, id=case["name"]) for case in load("hostile")["cases"]]
)
def test_a_hostile_expression_ends_inside_the_limits(
    case: dict[str, Any], measure: pathlib.Path
) -> None:
    recipe = recipe_of({"/path": case["expr"], "/next": "1"}, ["r"])

    outcomes = RecipeEvaluator(interpreter=str(measure)).evaluate(
        recipe, _results(case["nested_rows"]), at=AT
    )

    used = json.loads(pathlib.Path(f"{measure}.json").read_text())
    error = outcomes["/path"].error
    assert (error and error.code.value) == case["error"], error
    assert 10 << 20 < used["peak"] < 256 << 20
    assert 0 < used["cpu"] < 3
    after = outcomes["/next"].error
    assert (after and after.code.value) == ("not_run" if case["error"] == "timeout" else None)


@pytest.mark.skipif(sys.platform != "linux", reason="the memory limit holds on Linux alone")
def test_every_path_may_run_out_of_memory_in_turn() -> None:
    expr = "$length($pad('x', 200000000))"
    recipe = recipe_of({f"/{n}": expr for n in range(8)} | {"/last": "$count([1..100000])"})

    outcomes = RecipeEvaluator().evaluate(recipe, {"e": []}, at=AT)

    assert [o.error and o.error.code.value for o in outcomes.values()] == [
        *["out_of_memory"] * 8,
        None,
    ]


@pytest.mark.skipif(sys.platform != "linux", reason="the memory limit holds on Linux alone")
def test_a_path_leaves_no_memory_held_for_the_next() -> None:
    expr = "( $a := $pad('x', 60000000); $f := function($q){ $a & $q }; $g := [$f]; $length($a) )"

    outcomes = RecipeEvaluator().evaluate(
        recipe_of({f"/{n}": expr for n in range(8)}), {"e": []}, at=AT
    )

    assert [o.error or o.value for o in outcomes.values()] == [60_000_000] * 8


@pytest.mark.skipif(sys.platform != "linux", reason="the memory limit holds on Linux alone")
def test_memory_that_runs_out_beside_and_is_named_as_such() -> None:
    recipe = recipe_of({"/a": "true and $length($pad('x', 2000000000)) > 1"})

    outcome = RecipeEvaluator().evaluate(recipe, {"e": []}, at=AT)["/a"]

    assert outcome.error is not None
    assert outcome.error.code == "out_of_memory"


def test_the_host_keeps_its_own_limits() -> None:
    import resource

    kinds = (resource.RLIMIT_AS, resource.RLIMIT_CPU, resource.RLIMIT_CORE)
    before = [resource.getrlimit(kind) for kind in kinds], sys.getrecursionlimit(), os.getpid()

    RecipeEvaluator().evaluate(recipe_of({"/n": "1"}), {"e": []}, at=AT)

    after = [resource.getrlimit(kind) for kind in kinds], sys.getrecursionlimit(), os.getpid()
    assert after == before
