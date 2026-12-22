from __future__ import annotations

from django.db import models


class StoredSpendMarker(models.Model):
    """That one response reached one window, so a replay of it is not counted twice."""

    marker_sha256 = models.CharField(max_length=64, unique=True)
    expires_at = models.DateTimeField(db_index=True)

    def __str__(self) -> str:
        return self.marker_sha256
