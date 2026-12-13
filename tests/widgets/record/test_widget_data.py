from __future__ import annotations

from typing import Any

import pytest

from django_spec_agents.widgets.invalid_widget_error import InvalidWidgetError
from django_spec_agents.widgets.widget_data import widget_data
from tests.widgets.record.utils import DATA, drawn

_AGAIN = {"updateDataModel": {"surfaceId": "orders", "value": {}}}


@pytest.mark.parametrize(
    ("operations", "data"),
    [
        (drawn(), DATA),
        (drawn(None), {}),
        (drawn()[:2], {}),
        ([{"createSurface": {"surfaceId": "orders", "dataModel": DATA}}], DATA),
        ([{"updateDataModel": {"value": DATA}}], DATA),
        ([{"updateDataModel": {"path": "", "value": DATA}}], DATA),
    ],
)
def test_the_data_is_what_the_operations_write_at_the_root(
    operations: list[dict[str, Any]], data: Any
) -> None:
    assert widget_data(operations) == data


@pytest.mark.parametrize(
    ("operations", "said"),
    [
        (drawn(DATA, _AGAIN), "once"),
        ([{"createSurface": {"dataModel": {"old": 1}}}, _AGAIN], "once"),
        ([{"updateDataModel": {"path": "/total", "value": 3}}], "at the root"),
    ],
)
def test_data_written_twice_or_below_the_root_is_refused(
    operations: list[dict[str, Any]], said: str
) -> None:
    with pytest.raises(InvalidWidgetError, match=said) as refused:
        widget_data(operations)

    assert refused.value.field == "operations"
