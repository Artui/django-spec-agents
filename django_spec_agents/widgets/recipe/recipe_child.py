from __future__ import annotations

import datetime
import gc
import json
import math
import resource
import signal
import sys
from types import SimpleNamespace
from typing import Any, Self

# Run by path with `python -I` and never imported by the package: see `RecipeEvaluator`.
_MEMORY_BYTES = 256 * 1024 * 1024
_CPU_SECONDS = 2
_OUTPUT_BYTES = 64 * 1024
_OUTPUT_DEPTH = 64
_REFUSED = frozenset({"random", "shuffle", "eval"})


class _RefusedFunction(Exception): ...


class _NonFinite(Exception): ...


def recipe_child() -> None:
    """Limit this process before any third-party line runs, then answer the job on stdin."""
    _set_limits()
    import jsonata  # noqa: F401, PLC0415 - after the limits

    _refuse_functions()
    answers = sys.stdout.buffer
    sys.stdout = None
    job = json.loads(sys.stdin.buffer.read())
    _stop_the_clock(job["millis"])
    _check_the_library(job["millis"])
    answers.write(b"ready\n")
    answers.flush()
    for calls, expr in job["paths"]:
        answers.write(_answer(expr, calls, job["results"], job["params"]) + b"\n")
        answers.flush()
        gc.collect()


def _set_limits() -> None:
    """Cap this process; only macOS, which has no such limit, goes without the memory cap."""
    signal.signal(signal.SIGXCPU, signal.SIG_DFL)
    signal.pthread_sigmask(signal.SIG_UNBLOCK, {signal.SIGXCPU})
    _limit(resource.RLIMIT_CORE, 0, 0)
    _limit(resource.RLIMIT_CPU, _CPU_SECONDS, _CPU_SECONDS + 1)
    if sys.platform != "darwin":
        _limit(resource.RLIMIT_AS, _MEMORY_BYTES, _MEMORY_BYTES)


def _limit(kind: int, soft: int, hard: int) -> None:
    """Lower one limit, keeping a lower one the host has set, which may not be raised."""
    ceiling = resource.getrlimit(kind)[1]
    if ceiling != resource.RLIM_INFINITY:
        soft, hard = min(soft, ceiling), min(hard, ceiling)
    resource.setrlimit(kind, (soft, hard))


def _refuse_functions() -> None:
    """Refuse chance and nested source as the parser reads them, on any branch."""
    from jsonata.tokenizer import Tokenizer  # noqa: PLC0415 - after the limits

    create = Tokenizer.create

    def checked(self: Any, type: str | None, value: Any) -> Any:
        if type == "variable" and value in _REFUSED:
            raise _RefusedFunction(f"${value} may not be used")
        return create(self, type, value)

    Tokenizer.create = checked


def _stop_the_clock(millis: int) -> None:
    """Hold both clocks the library reads at one instant: `$now`, `$millis` and `$toMillis`."""
    from jsonata import datetimeutils  # noqa: PLC0415 - after the limits
    from jsonata.timebox import Timebox  # noqa: PLC0415 - after the limits

    class Stopped(datetime.datetime):
        @classmethod
        def utcnow(cls) -> Self:
            return cls(1970, 1, 1) + datetime.timedelta(milliseconds=millis)

    Timebox.current_milli_time = lambda: millis  # ty: ignore[invalid-assignment]
    stopped = SimpleNamespace(**vars(datetime) | {"datetime": Stopped})
    vars(datetimeutils)["datetime"] = stopped


def _check_the_library(millis: int) -> None:
    """End the child where a later release of the library no longer goes by what was replaced."""
    if _evaluate("$millis()", {}, {}) != millis:
        raise RuntimeError("the library reads another clock")
    for name in _REFUSED:
        try:
            _evaluate(f"${name}", {}, {})
        except _RefusedFunction:
            continue
        raise RuntimeError(f"the library lets ${name} through")


def _answer(expr: str, calls: list[str], results: dict[str, str], params: dict[str, str]) -> bytes:
    """One path's line, from results parsed anew: a group over an empty list changes it."""
    try:
        value = _evaluate(expr, {call: json.loads(results[call]) for call in calls}, params)
        if value is None:
            return _error("no_value", "the expression answered nothing")
        text = json.dumps(_plain(value), ensure_ascii=False).encode("utf-8", "surrogatepass")
        if len(text) > _OUTPUT_BYTES:
            return _error("output_too_large", f"the answer is {len(text)} bytes")
        return b'{"value": ' + text + b"}"
    except _RefusedFunction as error:
        return _error("refused_function", str(error))
    except _NonFinite:
        return _error("non_finite", "the answer holds a number that is not finite")
    except Exception as error:
        return _failed(error)


def _failed(error: Exception) -> bytes:
    """The line for an error, which the right side of `and` and `or` wraps in one of its own."""
    for cause in (error, error.__context__):
        if isinstance(cause, MemoryError):
            return _error("out_of_memory", "the memory limit stopped it")
        if isinstance(cause, RecursionError):
            return _error("too_deep", "it recurses, or its answer nests, too deeply")
    return _error("failed", f"{type(error).__name__}: {error}"[:200])


def _error(code: str, message: str) -> bytes:
    return json.dumps({"error": code, "message": message}).encode()


def _evaluate(expr: str, calls: dict[str, Any], params: dict[str, str]) -> Any:
    """The raw answer, where the library's own null is null and `None` is no answer."""
    from jsonata import Jsonata  # noqa: PLC0415 - after the limits

    expression = Jsonata(expr)
    expression.set_output_convert_nulls(False)
    expression.set_validate_input(False)
    return expression.evaluate({"calls": calls}, {"params": params})


def _plain(value: Any, depth: int = 0) -> Any:
    """An answer as JSON data: the library's null is `None`, and its lists are plain."""
    from jsonata.utils import Utils  # noqa: PLC0415 - after the limits

    if depth > _OUTPUT_DEPTH:
        raise RecursionError
    if value is Utils.NULL_VALUE:
        return None
    if isinstance(value, dict):
        return {key: _plain(item, depth + 1) for key, item in value.items()}
    if isinstance(value, list):
        return [_plain(item, depth + 1) for item in value]
    if isinstance(value, float) and not math.isfinite(value):
        raise _NonFinite
    return value


if __name__ == "__main__":
    recipe_child()
