from __future__ import annotations

from django.db import models


class StoredSpendCounter(models.Model):
    """One spend window's counters, keyed by the SHA-256 of its key so a key of any length
    fits the index. Dollars are whole billionths; a NULL ``expires_at`` never expires.
    """

    key_sha256 = models.CharField(max_length=64, unique=True)
    key = models.TextField()
    usd_nanos = models.BigIntegerField(default=0)
    tokens = models.BigIntegerField(default=0)
    requests = models.BigIntegerField(default=0)
    unpriced = models.BigIntegerField(default=0)
    expires_at = models.DateTimeField(null=True, blank=True, default=None)

    class Meta:
        indexes = (models.Index(fields=["expires_at"]),)

    def __str__(self) -> str:
        return self.key
