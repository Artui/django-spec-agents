from __future__ import annotations

import time
from collections.abc import Collection
from typing import Any

from jsonata import Jsonata, Utils

from django_spec_agents.widgets.recipe.types.recipe_bounds import RecipeBounds
from django_spec_agents.widgets.recipe.types.recipe_error import RecipeError
from django_spec_agents.widgets.recipe.types.recipe_error_code import RecipeErrorCode


class EvaluationMeter:
    """Stops one evaluation at its bounds; the library's timebox measures no sizes."""

    def __init__(self, bounds: RecipeBounds, single_steps: Collection[int]) -> None:
        self._bounds = bounds
        self._single_steps = single_steps
        self._depth = 0
        self._started = time.thread_time()
        # Keyed by identity, each entry holding its container so the identity stays taken.
        self._sizes: dict[int, tuple[Any, int]] = {}

    def attach(self, jsonata: Jsonata) -> None:
        """Watch every evaluation of ``jsonata``."""
        jsonata.environment.set_evaluate_entry_callback(self._enter)
        jsonata.environment.set_evaluate_exit_callback(self._leave)

    def _enter(self, node: Any, data: Any, environment: Any) -> None:
        self._depth += 1
        if self._depth > self._bounds.depth:
            message = f"nests over {self._bounds.depth} evaluations"
            raise RecipeError(RecipeErrorCode.TOO_DEEP, message)
        self._check_time()

    def _leave(self, node: Any, data: Any, environment: Any, value: Any) -> None:
        self._depth -= 1
        self._check_time()
        if id(node) in self._single_steps and _is_plain_list(value):
            message = "a list is read where one value goes; write [ ... ] around the path"
            raise RecipeError(RecipeErrorCode.COLLAPSED_LIST, message)
        if self._size(value) > self._bounds.value_size:
            message = f"a value is over {self._bounds.value_size} nodes and characters"
            raise RecipeError(RecipeErrorCode.VALUE_TOO_LARGE, message)

    def _check_time(self) -> None:
        if time.thread_time() - self._started > self._bounds.cpu_seconds:
            message = f"ran over {self._bounds.cpu_seconds} s of CPU time"
            raise RecipeError(RecipeErrorCode.TIMEOUT, message)

    def _size(self, value: Any) -> int:
        """A value's nodes and characters as written out, a shared part counted each time."""
        if isinstance(value, str):
            return 1 + len(value)
        if not isinstance(value, (dict, list)):
            return 1
        known = self._sizes.get(id(value))
        if known is None:
            if len(value) > self._bounds.items:
                message = f"a list or object holds over {self._bounds.items} items"
                raise RecipeError(RecipeErrorCode.TOO_MANY_ITEMS, message)
            parts = value.values() if isinstance(value, dict) else value
            size = 1 + sum(map(self._size, parts))
            if isinstance(value, dict):
                size += sum(map(len, value))
            known = self._sizes[id(value)] = (value, size)
        return known[1]


def _is_plain_list(value: Any) -> bool:
    return isinstance(value, list) and not Utils.is_sequence(value)
