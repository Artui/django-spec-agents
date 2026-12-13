from __future__ import annotations

from django.core.exceptions import PermissionDenied


class WidgetWriteRefusedError(PermissionDenied):
    """The `WidgetPolicy` refused this caller's save."""


__all__ = ["WidgetWriteRefusedError"]
