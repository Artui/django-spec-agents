from __future__ import annotations

import copy
import pickle
from collections.abc import Callable
from typing import Any

import pytest

from django_spec_agents.widgets.invalid_widget_error import InvalidWidgetError


class _HostError(InvalidWidgetError):
    def __init__(self, limit: int) -> None:
        super().__init__(f"At most {limit}.", field="scope", code="no_viewer")
        self.limit = limit


def test_an_error_without_a_code_has_none() -> None:
    error = InvalidWidgetError("A widget needs a title.", field="title")

    assert (str(error), error.field, error.code) == ("A widget needs a title.", "title", None)


@pytest.mark.parametrize("carry", [lambda e: pickle.loads(pickle.dumps(e)), copy.copy])
@pytest.mark.parametrize(
    "build",
    [
        lambda: InvalidWidgetError("No.", field="title"),
        lambda: InvalidWidgetError("No.", field="scope", code="frozen_path"),
        lambda: _HostError(3),
    ],
)
def test_a_carried_error_is_whole(
    carry: Callable[[InvalidWidgetError], InvalidWidgetError],
    build: Callable[[], InvalidWidgetError],
) -> None:
    error = build()
    carried: Any = carry(error)

    assert type(carried) is type(error)
    assert (str(carried), vars(carried)) == (str(error), vars(error))
