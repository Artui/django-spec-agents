from __future__ import annotations

from typing import Any

ALLOWED: set[tuple[Any, Any]] = set()
ASKED: list[tuple[Any, Any]] = []


def may_impersonate(actor: Any, subject: Any) -> bool:
    ASKED.append((actor.pk, subject.pk))
    return (actor.pk, subject.pk) in ALLOWED
