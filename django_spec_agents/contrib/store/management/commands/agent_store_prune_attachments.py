from __future__ import annotations

from argparse import ArgumentParser
from typing import Any

from django.core.management.base import BaseCommand
from django.db import router
from django.utils import timezone

from django_spec_agents.contrib.store.models import StoredAttachment, WidgetAttachment
from django_spec_agents.contrib.store.types.attachment_deletion import AttachmentDeletion
from django_spec_agents.contrib.store.utils import (
    delete_unreferenced,
    orphaned_widget_links,
    parse_age,
    preview_attachment_deletion,
    unreferenced_attachments,
)

_DEFAULT_AGE = "24h"


class Command(BaseCommand):
    """Delete uploads nothing refers to, and old enough to be safe, after deleted widgets' links."""

    help = "Delete unreferenced attachments older than a threshold (default 24h)."

    def add_arguments(self, parser: ArgumentParser) -> None:
        parser.add_argument(
            "--older-than",
            default=_DEFAULT_AGE,
            help=(
                "Minimum age before an unreferenced attachment may be deleted, as "
                "a number with a unit: 30m, 24h, 7d. A bare number means hours. "
                f"Default {_DEFAULT_AGE}."
            ),
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Report what would be deleted, and delete nothing.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        age = parse_age(options["older_than"])
        cutoff = timezone.now() - age
        orphans = orphaned_widget_links()
        rows = StoredAttachment.objects.using(router.db_for_write(StoredAttachment))
        candidates = list(
            unreferenced_attachments(rows, ignoring=orphans)
            .filter(created_at__lt=cutoff)
            .order_by("pk")
        )
        if options["dry_run"]:
            self._released("Would release", len(orphans))
            self._report("Would delete", preview_attachment_deletion(candidates))
            return
        WidgetAttachment.objects.filter(pk__in=orphans).delete()
        self._released("Released", len(orphans))
        self._report("Deleted", delete_unreferenced(row.pk for row in candidates))

    def _released(self, verb: str, links: int) -> None:
        if links:
            self.stdout.write(f"{verb} {links} file reference(s) of widgets that no longer exist.")

    def _report(self, verb: str, deletion: AttachmentDeletion) -> None:
        self.stdout.write(
            f"{verb} {deletion.rows} attachment row(s) and {deletion.blobs} stored "
            f"file(s), freeing {deletion.bytes_freed} byte(s)."
        )


__all__ = ["Command"]
