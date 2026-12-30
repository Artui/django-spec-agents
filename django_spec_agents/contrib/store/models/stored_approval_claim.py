from __future__ import annotations

from django.db import models


class StoredApprovalClaim(models.Model):
    """The run ``claimed_by`` holding a call's approval, which ``run_id`` asked for, for a lease.
    Settled, it never lapses, and it outlives its thread: it stops the call running twice.
    """

    owner_id = models.CharField(max_length=255, blank=True, default="")
    run_id = models.CharField(max_length=255)
    tool_call_digest = models.CharField(max_length=64)
    claimed_by = models.TextField()
    claimed_at = models.DateTimeField()
    lease_expires_at = models.DateTimeField()
    settled_at = models.DateTimeField(null=True, blank=True, default=None)

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=["owner_id", "run_id", "tool_call_digest"],
                name="django_spec_agents_approval_claim_owner_run_call_unique",
            ),
        )

    def __str__(self) -> str:
        return f"{self.run_id}:{self.tool_call_digest[:12]}@{self.claimed_by}"
