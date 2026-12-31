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
    idempotency_key = models.TextField(null=True, blank=True, default=None)
    # The key holds a tool call id, so it can be longer than an index takes.
    idempotency_digest = models.CharField(max_length=64, null=True, blank=True, default=None)

    class Meta:
        indexes = (models.Index(fields=["owner_id", "conversation_id", "run_id"]),)
        # Unconditional, as NULL never equals NULL, since MySQL has no conditional constraint.
        constraints = (
            models.UniqueConstraint(
                fields=["owner_id", "run_id", "idempotency_digest"],
                name="django_spec_agents_step_event_owner_run_key_unique",
            ),
        )

    def __str__(self) -> str:
        return f"{self.run_id}:{self.kind}"
