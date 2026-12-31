from __future__ import annotations

from django.db import models


class StoredSnapshot(models.Model):
    """A message history a run can be resumed or forked from."""

    run_id = models.CharField(max_length=255)
    owner_id = models.CharField(max_length=255, blank=True, default="")
    step_index = models.IntegerField()
    messages = models.JSONField(default=list)
    conversation_id = models.CharField(max_length=255, null=True, blank=True, default=None)
    parent_run_id = models.CharField(max_length=255, null=True, blank=True, default=None)
    agent_name = models.TextField(null=True, blank=True, default=None)
    timestamp = models.DateTimeField()
    state = models.CharField(
        max_length=16,
        default="complete",
        choices=[("complete", "complete"), ("interrupted", "interrupted")],
    )
    idempotency_key = models.TextField(null=True, blank=True, default=None)

    class Meta:
        indexes = (
            models.Index(fields=["owner_id", "run_id"]),
            models.Index(fields=["owner_id", "conversation_id", "run_id"]),
        )

    def __str__(self) -> str:
        return f"{self.run_id}@{self.step_index}"
