from __future__ import annotations

import json
import math
from collections.abc import Collection, Mapping
from typing import Any

from jsonata import Jsonata, Utils
from jsonata.jexception import JException

from django_spec_agents.widgets.recipe.evaluation_meter import EvaluationMeter
from django_spec_agents.widgets.recipe.types.recipe_bounds import RecipeBounds
from django_spec_agents.widgets.recipe.types.recipe_error import RecipeError
from django_spec_agents.widgets.recipe.types.recipe_error_code import RecipeErrorCode

_CODES = {
    "D2014": RecipeErrorCode.TOO_MANY_ITEMS,
    "D2015": RecipeErrorCode.TOO_MANY_ITEMS,
    "D1001": RecipeErrorCode.NON_FINITE,
    "D3061": RecipeErrorCode.NON_FINITE,
}


def run_expression(
    jsonata: Jsonata,
    data: Mapping[str, Any],
    *,
    parameters: Mapping[str, str],
    bounds: RecipeBounds,
    single_steps: Collection[int] = (),
) -> Any:
    """Evaluate a parsed expression inside ``bounds``; the profile is the caller's to check."""
    jsonata.sequence = bounds.items
    jsonata.set_validate_input(False)
    jsonata.set_output_convert_nulls(False)
    EvaluationMeter(bounds, single_steps).attach(jsonata)
    try:
        value = jsonata.evaluate(data, {"params": dict(parameters)})
        if value is None:
            raise RecipeError(RecipeErrorCode.NO_VALUE, "the expression answered nothing")
        return _Output(bounds).read(value)
    except RecipeError:
        raise
    except JException as error:
        code = _CODES.get(error.get_error(), RecipeErrorCode.FAILED)
        raise RecipeError(code, str(error)) from error
    except RecursionError as error:
        raise RecipeError(RecipeErrorCode.TOO_DEEP, str(error)) from error
    except ArithmeticError as error:
        raise RecipeError(RecipeErrorCode.NON_FINITE, str(error)) from error
    except Exception as error:
        raise RecipeError(RecipeErrorCode.FAILED, repr(error)) from error


class _Output:
    """Copies a result out as JSON, counting as it goes: shared parts can be huge written out."""

    def __init__(self, bounds: RecipeBounds) -> None:
        self._limit = bounds.output_bytes
        self._depth = bounds.depth
        self._bytes = 0

    def read(self, value: Any, depth: int = 0) -> Any:
        if depth > self._depth:
            raise RecipeError(RecipeErrorCode.TOO_DEEP, f"the value nests over {self._depth}")
        if isinstance(value, dict):
            self._count(2 + len(value))
            return {self.read(key): self.read(item, depth + 1) for key, item in value.items()}
        if isinstance(value, (list, range)):
            self._count(1 + len(value))
            return [self.read(item, depth + 1) for item in value]
        if value is None or value is Utils.NULL_VALUE:
            value = None
        elif isinstance(value, float) and not math.isfinite(value):
            raise RecipeError(RecipeErrorCode.NON_FINITE, f"{value} is not a JSON number")
        elif not isinstance(value, (bool, int, float, str)):
            raise RecipeError(RecipeErrorCode.NOT_DATA, "the expression answered a function")
        self._count(len(json.dumps(value, ensure_ascii=False).encode()))
        return value

    def _count(self, size: int) -> None:
        self._bytes += size
        if self._bytes > self._limit:
            message = f"the value is over {self._limit} bytes"
            raise RecipeError(RecipeErrorCode.OUTPUT_TOO_LARGE, message)
