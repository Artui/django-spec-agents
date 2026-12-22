from __future__ import annotations

from typing import Any

from django.contrib.auth import get_user_model

ALLOWED: set[tuple[Any, Any]] = set()
ASKED: list[tuple[Any, Any]] = []


def may_impersonate(actor: Any, subject: Any) -> bool:
    ASKED.append((actor.pk, subject.pk))
    return (actor.pk, subject.pk) in ALLOWED


def may_change_users(actor: Any, subject: Any) -> bool:
    asked = get_user_model().objects.filter(pk=actor.pk, is_active=True).first()
    return asked is not None and asked.has_perm("auth.change_user") and not subject.is_staff
