from __future__ import annotations

from django.db import models


class StoredRun(models.Model):
    """Lineage metadata for one agent run, one row per ``(owner_id, run_id)``.

    The harness's ``RunRecord`` plus ``owner_id``, which every query filters by."""

    run_id = models.CharField(max_length=255)
    owner_id = models.CharField(max_length=255, blank=True, default="")
    conversation_id = models.CharField(max_length=255, null=True, blank=True, default=None)
    parent_run_id = models.CharField(max_length=255, null=True, blank=True, default=None)
    agent_name = models.TextField(null=True, blank=True, default=None)
    metadata = models.JSONField(default=dict)
    started_at = models.DateTimeField()
    registration_id = models.TextField(null=True, blank=True, default=None)

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=["owner_id", "run_id"], name="django_spec_agents_run_owner_run_unique"
            ),
        )
        indexes = (
            models.Index(fields=["owner_id", "started_at"]),
            models.Index(fields=["owner_id", "conversation_id", "started_at"]),
        )

    def __str__(self) -> str:
        return self.run_id
