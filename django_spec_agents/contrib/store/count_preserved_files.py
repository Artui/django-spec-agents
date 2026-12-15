from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from django_spec_agents.contrib.store.enqueued_deliveries import enqueued_deliveries
from django_spec_agents.contrib.store.holds_preserved_bytes import holds_preserved_bytes


def count_preserved_files(messages: Any) -> int:
    """How many ``pydantic_ai_file`` activities in ``messages`` hold bytes, nested ones too."""
    if not isinstance(messages, list):
        return 0
    return sum(1 for message in _every_message(messages) if holds_preserved_bytes(message))


def _every_message(messages: list[Any]) -> Iterator[Any]:
    """Each message, with an enqueued activity's delivered messages in its place."""
    for message in messages:
        deliveries = enqueued_deliveries(message)
        yield from (message,) if deliveries is None else deliveries


__all__ = ["count_preserved_files"]
