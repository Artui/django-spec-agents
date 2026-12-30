from __future__ import annotations

from django.db import models

from django_spec_agents.contrib.store.models.stored_conversation import StoredConversation


class StoredMessage(models.Model):
    """One message of a conversation, verbatim, at its position in the transcript.

    ``digest`` is ``message_digest`` of the message as saved, so a save need not read ``body``."""

    conversation = models.ForeignKey(
        StoredConversation,
        on_delete=models.CASCADE,
        related_name="message_rows",
        db_index=False,
    )
    position = models.PositiveIntegerField()
    body = models.JSONField(null=True)
    digest = models.CharField(max_length=64)

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=["conversation", "position"],
                name="django_spec_agents_message_conversation_position_unique",
            ),
        )

    def __str__(self) -> str:
        return f"{self.conversation.thread_id}#{self.position}"
