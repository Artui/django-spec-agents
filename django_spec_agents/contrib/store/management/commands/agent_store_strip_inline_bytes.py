from __future__ import annotations

import json
from argparse import ArgumentParser
from typing import Any

from django.core.management.base import BaseCommand

from django_spec_agents.contrib.store.count_preserved_files import count_preserved_files
from django_spec_agents.contrib.store.models import StoredMessage
from django_spec_agents.contrib.store.strip_inline_binary_parts import strip_inline_binary_parts
from django_spec_agents.contrib.store.utils import message_digest

# Rows read at a time: each one may hold a whole file.
_CHUNK_SIZE = 20


class Command(BaseCommand):
    """Remove inlined file bytes from conversations already stored."""

    help = "Strip inlined base64 file content from stored conversation messages."

    def add_arguments(self, parser: ArgumentParser) -> None:
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Report what would be reclaimed, and change nothing.",
        )
        parser.add_argument(
            "--include-preserved",
            action="store_true",
            help="Also strip the files the project asked the AG-UI adapter to keep.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        dry_run: bool = options["dry_run"]
        include_preserved: bool = options["include_preserved"]
        rewritten: set[int] = set()
        reclaimed = 0
        preserved = 0
        for row in StoredMessage.objects.order_by("pk").iterator(chunk_size=_CHUNK_SIZE):
            preserved += count_preserved_files([row.body])
            (body,), changed = strip_inline_binary_parts(
                [row.body], include_preserved=include_preserved
            )
            if not changed:
                continue
            rewritten.add(row.conversation_id)
            reclaimed += _encoded_size(row.body) - _encoded_size(body)
            if not dry_run:
                # The digest moves with the body, or the next save would rewrite from here on.
                StoredMessage.objects.filter(pk=row.pk).update(
                    body=body, digest=message_digest(body)
                )
        verb = "Would rewrite" if dry_run else "Rewrote"
        self.stdout.write(
            f"{verb} {len(rewritten)} conversation(s), reclaiming {reclaimed} byte(s)."
        )
        if not preserved:
            return
        if include_preserved:
            self.stdout.write(
                f"{'Would strip' if dry_run else 'Stripped'} {preserved} preserved file(s)."
            )
        else:
            self.stdout.write(
                f"Left {preserved} preserved file(s) in place, because the project asked to keep "
                "them; --include-preserved strips them."
            )


def _encoded_size(message: Any) -> int:
    """The size of ``message`` as compact JSON."""
    return len(json.dumps(message, separators=(",", ":"), default=str))


__all__ = ["Command"]
