from __future__ import annotations

from django.db import models

from django_spec_agents.contrib.store.models.stored_attachment import StoredAttachment


class WidgetAttachment(models.Model):
    """A saved widget's reference to a file it shows, keyed ``app_label.model_name:pk``."""

    widget_key = models.CharField(max_length=255)
    attachment = models.ForeignKey(
        StoredAttachment, on_delete=models.CASCADE, related_name="widget_links"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=["widget_key", "attachment"],
                name="django_spec_agents_widget_attachment_unique",
            ),
        )

    def __str__(self) -> str:
        return f"{self.widget_key}:{self.attachment.attachment_id}"
