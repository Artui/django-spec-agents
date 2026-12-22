from __future__ import annotations

from django.db import models


class StoredMemory(models.Model):
    """One durable memory file, one row per ``(owner_id, path)``."""

    owner_id = models.CharField(max_length=255, blank=True, default="")
    path = models.CharField(max_length=500)
    content = models.TextField(blank=True, default="")
    version = models.CharField(max_length=32)
    operation_id = models.CharField(max_length=255, null=True, blank=True, default=None)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=["owner_id", "path"],
                name="django_spec_agents_memory_owner_path_unique",
            ),
        )

    def __str__(self) -> str:
        return self.path
