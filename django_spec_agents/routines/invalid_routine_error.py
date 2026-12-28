from __future__ import annotations

from collections.abc import Mapping
from typing import Any


class InvalidRoutineError(ValueError):
    """A routine, a schedule or a grant that breaks a name, size, count or vocabulary rule.

    `field` names the `RoutineDraft` field at fault, `None` for a rule about no single field.
    `code` is one of `ROUTINE_REFUSAL_CODES`, and `params` holds the JSON values a reworded
    message needs, such as `limit`. An error raised without them has `None` and an empty `params`.
    """

    def __init__(
        self,
        *args: object,
        field: str | None = None,
        code: str | None = None,
        params: Mapping[str, Any] | None = None,
    ) -> None:
        super().__init__(*args)
        self.field = field
        self.code = code
        self.params: dict[str, Any] = dict(params or {})
