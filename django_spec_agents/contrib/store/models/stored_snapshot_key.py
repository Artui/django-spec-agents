from __future__ import annotations

from django.db import models


class StoredSnapshotKey(models.Model):
    """The digest of a saved snapshot's ``idempotency_key``. It outlives the snapshot, which a
    newer one supersedes, so that a retry cannot bring it back, and goes with its run.
    """

    owner_id = models.CharField(max_length=255, blank=True, default="")
    run_id = models.CharField(max_length=255)
    idempotency_digest = models.CharField(max_length=64)

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=["owner_id", "run_id", "idempotency_digest"],
                name="django_spec_agents_snapshot_key_owner_run_key_unique",
            ),
        )

    def __str__(self) -> str:
        return f"{self.run_id}:{self.idempotency_digest[:12]}"
