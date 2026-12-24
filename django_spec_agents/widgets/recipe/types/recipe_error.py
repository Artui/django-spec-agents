from __future__ import annotations

from typing import Any

from django_spec_agents.widgets.recipe.types.recipe_error_code import RecipeErrorCode


class RecipeError(ValueError):
    """A recipe refused, or a path that failed. The message may quote data: log it, never serve it."""  # noqa: E501

    def __init__(self, code: RecipeErrorCode, message: str) -> None:
        super().__init__(message)
        self.code = code

    def __reduce__(self) -> tuple[Any, ...]:
        """An exception is rebuilt from `args` alone, which `__init__` refuses."""
        return ValueError.__new__, (type(self), *self.args), self.__dict__
