from __future__ import annotations

from django.db import models

from django_spec_agents.contrib.store.models.stored_run_log import StoredRunLog


class StoredRunEvent(models.Model):
    """One numbered, opaque entry in a run's log."""

    log = models.ForeignKey(
        StoredRunLog,
        on_delete=models.CASCADE,
        related_name="events",
        db_index=False,
    )
    seq = models.PositiveIntegerField()
    event = models.JSONField()
    created_at = models.DateTimeField()

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=["log", "seq"], name="django_spec_agents_run_event_log_seq_unique"
            ),
        )

    def __str__(self) -> str:
        return f"{self.log.run_id}#{self.seq}"
