from __future__ import annotations

from django.db import models


class StoredConversation(models.Model):
    """The reference conversation row, one per ``(owner_id, scope, thread_id)``.

    An absent scope is NULL, so it takes its own constraint, as ``StoredInboxClaim``'s does."""

    thread_id = models.CharField(max_length=255)
    owner_id = models.CharField(max_length=255, blank=True, default="")
    scope = models.CharField(max_length=255, null=True, blank=True, default=None)
    title = models.CharField(max_length=255, blank=True, default="")
    preview = models.TextField(blank=True, default="")
    parent_thread_id = models.CharField(max_length=255, null=True, blank=True, default=None)
    parent_scope = models.CharField(max_length=255, null=True, blank=True, default=None)
    lineage = models.JSONField(null=True, blank=True, default=None)
    routine_id = models.CharField(max_length=255, null=True, blank=True, default=None)
    attachments = models.ManyToManyField(
        "StoredAttachment",
        through="ConversationAttachment",
        related_name="conversations",
        blank=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=["owner_id", "scope", "thread_id"],
                condition=models.Q(scope__isnull=False),
                name="django_spec_agents_store_owner_scope_thread_unique",
            ),
            models.UniqueConstraint(
                fields=["owner_id", "thread_id"],
                condition=models.Q(scope__isnull=True),
                name="django_spec_agents_store_owner_thread_unique",
            ),
        )
        indexes = (models.Index(fields=["owner_id", "scope", "-updated_at"]),)

    def __str__(self) -> str:
        return self.title or self.thread_id
