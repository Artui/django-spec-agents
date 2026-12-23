from __future__ import annotations

from typing import Any, Literal


class InvalidWidgetError(ValueError):
    """A widget that breaks a rule; `field` names the field. The message may name a key of the data.

    A pointer in it can be a key of the saved data, so show it only to the person saving. `code`
    is safe to show anyone, and says which rule refused a change of scope: `frozen_path`,
    `unavailable_button` or `no_viewer`. The list is closed. Every other refusal has `None`.
    """

    def __init__(
        self,
        message: str,
        *,
        field: str,
        code: Literal["frozen_path", "unavailable_button", "no_viewer"] | None = None,
    ) -> None:
        super().__init__(message)
        self.field = field
        self.code = code

    def __reduce__(self) -> tuple[Any, ...]:
        """An exception is rebuilt from its message alone, which `__init__` refuses."""
        return ValueError.__new__, (type(self), *self.args), self.__dict__


__all__ = ["InvalidWidgetError"]
