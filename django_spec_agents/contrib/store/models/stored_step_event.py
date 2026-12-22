from __future__ import annotations

from django.db import models


class StoredStepEvent(models.Model):
    """One append-only step event at a run/model/tool boundary."""

    run_id = models.CharField(max_length=255)
    owner_id = models.CharField(max_length=255, blank=True, default="")
    kind = models.CharField(max_length=32)
    step_index = models.IntegerField()
    timestamp = models.DateTimeField()
    conversation_id = models.CharField(max_length=255, null=True, blank=True, default=None)
    parent_run_id = models.CharField(max_length=255, null=True, blank=True, default=None)
    agent_name = models.TextField(null=True, blank=True, default=None)
    tool_call_id = models.CharField(max_length=255, null=True, blank=True, default=None)
    tool_name = models.TextField(null=True, blank=True, default=None)
    error = models.TextField(null=True, blank=True, default=None)
    metadata = models.JSONField(default=dict)

    class Meta:
        indexes = (models.Index(fields=["owner_id", "run_id"]),)

    def __str__(self) -> str:
        return f"{self.run_id}:{self.kind}"
