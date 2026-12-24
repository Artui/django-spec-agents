from __future__ import annotations

import copy
import pickle
from collections.abc import Callable

import pytest

from django_spec_agents.widgets.recipe.types.recipe_error import RecipeError
from django_spec_agents.widgets.recipe.types.recipe_error_code import RecipeErrorCode


@pytest.mark.parametrize(
    "carry", [lambda e: pickle.loads(pickle.dumps(e)), copy.copy, copy.deepcopy]
)
def test_a_carried_error_is_whole(carry: Callable[[RecipeError], RecipeError]) -> None:
    carried = carry(RecipeError(RecipeErrorCode.TIMEOUT, "No time was left."))

    assert type(carried) is RecipeError
    assert (str(carried), carried.args) == ("No time was left.", ("No time was left.",))
    assert carried.code is RecipeErrorCode.TIMEOUT
