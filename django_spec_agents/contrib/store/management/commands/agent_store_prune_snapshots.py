from __future__ import annotations

from argparse import ArgumentParser
from typing import Any

from django.core.management.base import BaseCommand

from django_spec_agents.contrib.store.models import StoredSnapshot
from django_spec_agents.contrib.store.superseded_snapshots import superseded_snapshots

_BATCH = 1000


class Command(BaseCommand):
    """Delete the stored snapshots no resume or fork can read, the rule a save applies."""

    help = "Delete snapshot rows that no latest_snapshot read can return."

    def add_arguments(self, parser: ArgumentParser) -> None:
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Report what would be deleted, and delete nothing.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        superseded = superseded_snapshots(StoredSnapshot.objects.all())
        if options["dry_run"]:
            self.stdout.write(f"Would delete {superseded.count()} snapshot row(s).")
            return
        deleted = 0
        while pks := list(superseded.values_list("pk", flat=True)[:_BATCH]):
            # A delete signal makes Django load the rows: leave the bodies out.
            rows = StoredSnapshot.objects.filter(pk__in=pks).only("pk")
            deleted += rows.delete()[0]
        self.stdout.write(f"Deleted {deleted} snapshot row(s).")


__all__ = ["Command"]
