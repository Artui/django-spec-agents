from __future__ import annotations

from django.db import models

from django_spec_agents.contrib.store.attachment_storage import attachment_storage


class StoredAttachment(models.Model):
    """The reference durable attachment row for a model-backed store."""

    attachment_id = models.CharField(max_length=255)
    owner_id = models.CharField(max_length=255, blank=True, default="")
    thread_id = models.CharField(max_length=255, blank=True, default="")
    name = models.TextField(blank=True, default="")
    mime = models.TextField(blank=True, default="")
    size = models.PositiveBigIntegerField(default=0)
    sha256 = models.CharField(max_length=64, blank=True, default="")
    # Indexed: deleting a row must ask whether another row still points at the same blob.
    file = models.FileField(
        upload_to="django_pydantic_agent/attachments/",
        storage=attachment_storage,
        db_index=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=["owner_id", "attachment_id"],
                name="django_spec_agents_attachment_owner_id_unique",
            ),
        )
        indexes = (
            models.Index(fields=["owner_id", "-created_at"]),
            # Owner first, and only ever queried with an owner. An index on
            # ``sha256`` alone would make the query this store must never run —
            # "who else holds these bytes?", across tenants — the cheap one.
            models.Index(fields=["owner_id", "sha256"]),
        )

    def __str__(self) -> str:
        return self.name or self.attachment_id
