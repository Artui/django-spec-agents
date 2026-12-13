from __future__ import annotations


class InvalidWidgetError(ValueError):
    """A widget that breaks a rule; `field` names the field. The message quotes no saved value."""

    def __init__(self, message: str, *, field: str) -> None:
        super().__init__(message)
        self.field = field


__all__ = ["InvalidWidgetError"]
