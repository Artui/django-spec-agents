from __future__ import annotations

from django.db import models


class StoredRunLog(models.Model):
    """One run's event log for ``DefaultRunStore``: its thread, next number and end."""

    owner_id = models.CharField(max_length=255, blank=True, default="")
    run_id = models.CharField(max_length=255)
    thread_id = models.CharField(max_length=255)
    next_seq = models.PositiveIntegerField(default=1)
    started_at = models.DateTimeField()
    updated_at = models.DateTimeField()
    ended_at = models.DateTimeField(null=True, blank=True, default=None)

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=["owner_id", "run_id"], name="django_spec_agents_run_log_owner_run_unique"
            ),
        )
        indexes = (models.Index(fields=["updated_at"]),)

    def __str__(self) -> str:
        return self.run_id
