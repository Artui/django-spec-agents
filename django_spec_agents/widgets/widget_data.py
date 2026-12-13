from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from django_spec_agents.widgets.invalid_widget_error import InvalidWidgetError


def widget_data(operations: Sequence[dict[str, Any]]) -> Any:
    """The data a live widget's operations draw, which its recipe's pointers point into.

    It is the one value they write at the root, as `createSurface`'s `dataModel` or as an
    `updateDataModel`, and `{}` where they write none. Raises `InvalidWidgetError` where they
    write twice or below the root: what a later write hid would still reach every viewer.
    """
    written: list[Any] = []
    for operation in operations:
        if "dataModel" in (created := operation.get("createSurface", {})):
            written.append(created["dataModel"])
        if (update := operation.get("updateDataModel")) is not None:
            if update.get("path", "/") not in ("", "/"):
                raise InvalidWidgetError(
                    "A live widget writes its data at the root.", field="operations"
                )
            written.append(update.get("value"))
    if len(written) > 1:
        raise InvalidWidgetError("A live widget writes its data once.", field="operations")
    return {} if not written or written[0] is None else written[0]


__all__ = ["widget_data"]
