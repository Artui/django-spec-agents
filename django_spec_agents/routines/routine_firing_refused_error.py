from __future__ import annotations

from django.core.exceptions import PermissionDenied


class RoutineFiringRefusedError(PermissionDenied):
    """A routine may not fire now; `str()` of it says why, in words `paused_reason` keeps."""
