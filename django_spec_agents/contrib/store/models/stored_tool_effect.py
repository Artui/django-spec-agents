from __future__ import annotations

from django.db import models


class StoredToolEffect(models.Model):
    """A tool call's side-effect status."""

    run_id = models.CharField(max_length=255)
    owner_id = models.CharField(max_length=255, blank=True, default="")
    tool_call_id = models.CharField(max_length=255)
    tool_name = models.TextField()
    status = models.CharField(max_length=16)
    started_at = models.DateTimeField()
    ended_at = models.DateTimeField(null=True, blank=True, default=None)
    idempotency_key = models.TextField(null=True, blank=True, default=None)
    effect_summary = models.TextField(null=True, blank=True, default=None)

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=["owner_id", "run_id", "tool_call_id"],
                name="django_spec_agents_tool_effect_owner_run_call_unique",
            ),
        )
        indexes = (models.Index(fields=["owner_id", "run_id"]),)

    def __str__(self) -> str:
        return f"{self.run_id}:{self.tool_call_id}:{self.status}"
