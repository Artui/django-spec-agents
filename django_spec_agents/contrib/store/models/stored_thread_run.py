from __future__ import annotations

from django.db import models


class StoredThreadRun(models.Model):
    """One thread's run status for ``DefaultRunStore``: its claim, lease, park and read mark.

    The ``prior_`` columns keep what the live claim replaced, for ``release``."""

    owner_id = models.CharField(max_length=255, blank=True, default="")
    thread_id = models.CharField(max_length=255)
    status = models.CharField(
        max_length=16,
        default="idle",
        choices=[(s, s) for s in ("idle", "running", "waiting", "failed")],
    )
    reason = models.CharField(
        max_length=16,
        null=True,
        blank=True,
        default=None,
        choices=[(r, r) for r in ("error", "timed_out", "interrupted")],
    )
    waiting = models.JSONField(null=True, blank=True, default=None)
    active_run_id = models.CharField(max_length=255, null=True, blank=True, default=None)
    last_run_id = models.CharField(max_length=255, null=True, blank=True, default=None)
    lease_expires_at = models.DateTimeField(null=True, blank=True, default=None)
    cancel_requested_at = models.DateTimeField(null=True, blank=True, default=None)
    last_read_at = models.DateTimeField(null=True, blank=True, default=None)
    updated_at = models.DateTimeField(null=True, blank=True, default=None)
    prior_status = models.CharField(max_length=16, null=True, blank=True, default=None)
    prior_reason = models.CharField(max_length=16, null=True, blank=True, default=None)
    prior_waiting = models.JSONField(null=True, blank=True, default=None)
    prior_last_run_id = models.CharField(max_length=255, null=True, blank=True, default=None)

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=["owner_id", "thread_id"],
                name="django_spec_agents_thread_run_owner_thread_unique",
            ),
        )

    def __str__(self) -> str:
        return f"{self.thread_id}:{self.status}"
