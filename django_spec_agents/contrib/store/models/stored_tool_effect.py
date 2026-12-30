from __future__ import annotations

from typing import Any

import django
from django.db import models

# An old process claims approvals here, where it cannot see one in ``StoredApprovalClaim``.
# Django 5.1 renamed the argument, and 6.0 removed the old name.
_REFUSE_CLAIMS: dict[str, Any] = {
    "condition" if django.VERSION >= (5, 1) else "check": ~models.Q(
        status__in=["approval_claimed", "approval_settled"]
    )
}


class StoredToolEffect(models.Model):
    """A tool call's side-effect status, never a claim on its approval."""

    run_id = models.CharField(max_length=255)
    owner_id = models.CharField(max_length=255, blank=True, default="")
    tool_call_id = models.CharField(max_length=255)
    tool_name = models.TextField()
    status = models.CharField(max_length=16)
    started_at = models.DateTimeField()
    ended_at = models.DateTimeField(null=True, blank=True, default=None)
    idempotency_key = models.TextField(null=True, blank=True, default=None)
    effect_summary = models.TextField(null=True, blank=True, default=None)

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=["owner_id", "run_id", "tool_call_id"],
                name="django_spec_agents_tool_effect_owner_run_call_unique",
            ),
            models.CheckConstraint(
                **_REFUSE_CLAIMS,
                name="django_spec_agents_tool_effect_is_no_approval_claim",
            ),
        )
        indexes = (models.Index(fields=["owner_id", "run_id"]),)

    def __str__(self) -> str:
        return f"{self.run_id}:{self.tool_call_id}:{self.status}"
