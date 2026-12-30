from __future__ import annotations

from django.db import models

from django_spec_agents.contrib.store.models.stored_attachment import StoredAttachment
from django_spec_agents.contrib.store.models.stored_conversation import StoredConversation


class ConversationAttachment(models.Model):
    """One conversation's reference to one attachment."""

    conversation = models.ForeignKey(
        StoredConversation,
        on_delete=models.CASCADE,
        related_name="attachment_links",
        db_index=False,
    )
    attachment = models.ForeignKey(
        StoredAttachment, on_delete=models.CASCADE, related_name="conversation_links"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=["conversation", "attachment"],
                name="django_spec_agents_conversation_attachment_unique",
            ),
        )

    def __str__(self) -> str:
        return f"{self.conversation.thread_id}:{self.attachment.attachment_id}"
