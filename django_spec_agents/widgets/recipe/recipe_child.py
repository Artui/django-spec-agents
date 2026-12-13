from __future__ import annotations

import json
import math
import resource
import sys
from typing import Any

# Run by path with `python -I` and never imported by the package: see `RecipeEvaluator`.
_MEMORY_BYTES = 256 * 1024 * 1024
_CPU_SECONDS = 2
_OUTPUT_BYTES = 64 * 1024
_REFUSED = frozenset({"now", "millis", "random", "eval"})


class _RefusedFunction(Exception): ...


class _NonFinite(Exception): ...


def main() -> None:
    _set_limits()
    # Not at the top: the limits must hold before a third-party line runs.
    import jsonata  # noqa: F401

    _refuse_functions()
    answers = sys.stdout.buffer
    sys.stdout = None
    job = json.loads(sys.stdin.buffer.read())
    answers.write(b"ready\n")
    answers.flush()
    for calls, expr in job["paths"]:
        answers.write(_answer(expr, calls, job["results"], job["params"]) + b"\n")
        answers.flush()


def _set_limits() -> None:
    """Cap this process; only macOS, which has no such limit, goes without the memory cap."""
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
    """Refuse the clock, chance and nested source as the parser reads them, on any branch."""
    from jsonata.tokenizer import Tokenizer

    create = Tokenizer.create

    def checked(self: Any, type: str | None, value: Any) -> Any:
        if type == "variable" and value in _REFUSED:
            raise _RefusedFunction(f"${value} may not be used")
        return create(self, type, value)

    Tokenizer.create = checked


def _answer(expr: str, calls: list[str], results: dict[str, str], params: dict[str, str]) -> bytes:
    """One path's line, from results parsed anew: a group over an empty list changes the list."""
    try:
        value = _evaluate(expr, {call: json.loads(results[call]) for call in calls}, params)
        if value is None:
            return _error("no_value", "the expression answered nothing")
        text = json.dumps(_plain(value), ensure_ascii=False).encode("utf-8", "surrogatepass")
        if len(text) > _OUTPUT_BYTES:
            return _error("output_too_large", f"the answer is {len(text)} bytes")
        return b'{"value": ' + text + b"}"
    except MemoryError:
        return _error("out_of_memory", "the memory limit stopped it")
    except RecursionError:
        return _error("too_deep", "the recursion limit stopped it")
    except _RefusedFunction as error:
        return _error("refused_function", str(error))
    except _NonFinite:
        return _error("non_finite", "the answer holds a number that is not finite")
    except Exception as error:
        return _error("failed", f"{type(error).__name__}: {error}"[:200])


def _error(code: str, message: str) -> bytes:
    return json.dumps({"error": code, "message": message}).encode()


def _evaluate(expr: str, calls: dict[str, Any], params: dict[str, str]) -> Any:
    """The raw answer, where the library's own null is null and `None` is no answer."""
    from jsonata import Jsonata

    expression = Jsonata(expr)
    expression.set_output_convert_nulls(False)
    expression.set_validate_input(False)
    return expression.evaluate({"calls": calls}, {"params": params})


def _plain(value: Any) -> Any:
    """An answer as JSON data: the library's null is `None`, and its ranges are lists."""
    from jsonata.utils import Utils

    if value is Utils.NULL_VALUE:
        return None
    if isinstance(value, dict):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, (list, range)):
        return [_plain(item) for item in value]
    if isinstance(value, float) and not math.isfinite(value):
        raise _NonFinite
    return value


if __name__ == "__main__":
    main()
