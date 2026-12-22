from __future__ import annotations

from django.db import models


class StoredMemoryOperation(models.Model):
    """An idempotency receipt for one memory mutation."""

    owner_id = models.CharField(max_length=255, blank=True, default="")
    operation_id = models.CharField(max_length=255)
    fingerprint = models.TextField()
    version = models.CharField(max_length=32, null=True, blank=True, default=None)
    existed = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=["owner_id", "operation_id"],
                name="django_spec_agents_memory_owner_operation_unique",
            ),
        )

    def __str__(self) -> str:
        return self.operation_id
