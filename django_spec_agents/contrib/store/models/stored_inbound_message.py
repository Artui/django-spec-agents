from __future__ import annotations

from django.db import models

from django_spec_agents.child_sessions.types.inbound_kind import InboundKind


class StoredInboundMessage(models.Model):
    """One message waiting in a thread's inbound queue; ``id`` orders the queue."""

    owner_id = models.CharField(max_length=255, blank=True, default="")
    scope = models.CharField(max_length=255, null=True, blank=True, default=None)
    thread_id = models.CharField(max_length=255)
    kind = models.CharField(
        max_length=16, choices=[(kind.value, kind.value) for kind in InboundKind]
    )
    body = models.JSONField(null=True, blank=True, default=None)
    sender_thread_id = models.CharField(max_length=255, null=True, blank=True, default=None)
    sender_scope = models.CharField(max_length=255, null=True, blank=True, default=None)
    created_at = models.DateTimeField(auto_now_add=True)
    taken_by = models.CharField(max_length=255, null=True, blank=True, default=None)

    class Meta:
        indexes = (models.Index(fields=["owner_id", "scope", "thread_id", "id"]),)

    def __str__(self) -> str:
        return f"{self.scope or ''}:{self.thread_id}#{self.pk}"
