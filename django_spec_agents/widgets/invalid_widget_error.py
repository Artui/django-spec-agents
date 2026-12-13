from __future__ import annotations


class InvalidWidgetError(ValueError):
    """A widget that breaks a rule; `field` names the field. The message may name a key of the data.

    A pointer in it can be a key of the saved data, so show it only to the person saving.
    """

    def __init__(self, message: str, *, field: str) -> None:
        super().__init__(message)
        self.field = field


__all__ = ["InvalidWidgetError"]
