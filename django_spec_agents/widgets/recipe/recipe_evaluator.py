from __future__ import annotations

import datetime
import json
import pathlib
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Mapping
from typing import Any

from django_spec_agents.widgets.recipe.resolve_parameters import resolve_parameters
from django_spec_agents.widgets.recipe.types.path_outcome import PathOutcome
from django_spec_agents.widgets.recipe.types.recipe import Recipe
from django_spec_agents.widgets.recipe.types.recipe_error import RecipeError
from django_spec_agents.widgets.recipe.types.recipe_error_code import RecipeErrorCode
from django_spec_agents.widgets.recipe.types.recipe_path import RecipePath

_CHILD = str(pathlib.Path(__file__).with_name("recipe_child.py"))
_EPOCH = datetime.datetime(1970, 1, 1, tzinfo=datetime.UTC)
_RESULTS_BYTES = 1_000_000


class RecipeEvaluator:
    """Evaluates recipes, each refresh in a child process of its own under hard limits.

    Build one and share it between threads: it holds the number of children down to
    `max_children` at once, and a process with two evaluators may run twice as many.

    `interpreter` is the Python that runs the child and must have this package's
    dependencies. It defaults to `sys.executable`, which under some servers is not a
    Python. `timeout` is how long one `evaluate` may take, in seconds, the wait for a
    free child included.
    """

    def __init__(
        self, *, interpreter: str | None = None, timeout: float = 5.0, max_children: int = 2
    ) -> None:
        self._interpreter = interpreter or sys.executable or ""
        self._timeout = timeout
        self._slots = threading.BoundedSemaphore(max_children)

    def evaluate(
        self, recipe: Recipe, results: Mapping[str, Any], *, at: datetime.datetime
    ) -> dict[str, PathOutcome]:
        """Every path's value from the calls' `results`, by call id, at the instant `at`.

        Paths run in the recipe's order and share the limits. One that fails does so alone,
        and one that ends the child takes the paths after it along. Where no child can
        start, every path is `unavailable`: nothing is evaluated in this process. The
        calling thread waits, so an async caller runs this in a thread.
        """
        params = resolve_parameters(recipe, at=at)
        texts, bad = _as_json(results)
        outcomes = {pointer: _refusal(path, texts, bad) for pointer, path in recipe.paths.items()}
        runnable = {p: path for p, path in recipe.paths.items() if outcomes[p] is None}
        if runnable:
            job = {
                "results": texts,
                "params": params,
                "millis": (at - _EPOCH) // datetime.timedelta(milliseconds=1),
                "paths": [[path.calls, path.expr] for path in runnable.values()],
            }
            answered = self._run(json.dumps(job).encode(), len(runnable))
            outcomes |= zip(runnable, answered, strict=True)
        return {pointer: outcome for pointer, outcome in outcomes.items() if outcome is not None}

    def _run(self, job: bytes, paths: int) -> list[PathOutcome]:
        """One child's outcomes for its paths, in order: what it wrote before a kill counts."""
        deadline = time.monotonic() + self._timeout
        if not self._slots.acquire(timeout=self._timeout):
            return [_failure(RecipeErrorCode.UNAVAILABLE, "no child was free in time")] * paths
        try:
            child = subprocess.run(
                [self._interpreter, "-I", _CHILD],
                input=job,
                capture_output=True,
                env={},
                timeout=max(deadline - time.monotonic(), 0),
                check=False,
            )
        except subprocess.TimeoutExpired as expired:
            return _read(expired.stdout or b"", paths, _timed_out(), "it did not start in time")
        except OSError as error:
            return [_failure(RecipeErrorCode.UNAVAILABLE, f"no child started: {error}")] * paths
        finally:
            self._slots.release()
        reason = child.stderr.decode(errors="replace").strip()[-200:]
        return _read(child.stdout, paths, _ended(child.returncode), f"no child started: {reason}")


def _as_json(results: Mapping[str, Any]) -> tuple[dict[str, str], dict[str, PathOutcome]]:
    """Each result as JSON text, and the outcome of a path that reads one that has none."""
    texts, bad, size = {}, {}, 0
    for call, result in results.items():
        try:
            texts[call] = json.dumps(result, allow_nan=False, ensure_ascii=False)
        except (RecursionError, TypeError, ValueError) as error:
            bad[call] = _failure(RecipeErrorCode.NOT_DATA, f"{call!r} is not JSON: {error}")
        else:
            size += len(texts[call].encode("utf-8", "surrogatepass"))
    if size > _RESULTS_BYTES:
        large = _failure(RecipeErrorCode.RESULTS_TOO_LARGE, f"the results are {size} bytes")
        return {}, dict.fromkeys(results, large)
    return texts, bad


def _refusal(
    path: RecipePath, texts: Mapping[str, str], bad: Mapping[str, PathOutcome]
) -> PathOutcome | None:
    """The outcome of a path whose calls cannot be read, or `None` for one to run."""
    for call in path.calls:
        if call in bad:
            return bad[call]
        if call not in texts:
            return _failure(RecipeErrorCode.MISSING_RESULT, f"no result for {call!r}")
    return None


def _read(output: bytes, paths: int, ended: PathOutcome, unready: str) -> list[PathOutcome]:
    """The outcomes in a child's output, whose last line is whole only if it ends in a newline."""
    ready, *lines = output.split(b"\n")[:-1] or [b""]
    if ready != b"ready":
        return [_failure(RecipeErrorCode.UNAVAILABLE, unready)] * paths
    outcomes = [_outcome(line) for line in lines]
    if len(outcomes) < paths:
        outcomes.append(ended)
    after = _failure(RecipeErrorCode.NOT_RUN, "a path before it ended the child")
    return outcomes + [after] * (paths - len(outcomes))


def _outcome(line: bytes) -> PathOutcome:
    try:
        answer = json.loads(line.decode("utf-8", "surrogatepass"))
        if "error" in answer:
            return _failure(RecipeErrorCode(answer["error"]), answer["message"])
        return PathOutcome(value=answer["value"])
    except (KeyError, TypeError, ValueError) as error:
        return _failure(
            RecipeErrorCode.FAILED, f"the child wrote a line that is no answer: {error}"
        )


def _ended(returncode: int) -> PathOutcome:
    """The outcome of the path a child ended in. Windows has no SIGXCPU and no status below 0."""
    if returncode < 0 and returncode == -signal.SIGXCPU:
        return _failure(RecipeErrorCode.TIMEOUT, "the CPU limit stopped it")
    return _failure(RecipeErrorCode.FAILED, f"the child ended with status {returncode}")


def _timed_out() -> PathOutcome:
    return _failure(RecipeErrorCode.TIMEOUT, "the time limit stopped it")


def _failure(code: RecipeErrorCode, message: str) -> PathOutcome:
    return PathOutcome(error=RecipeError(code, message))
