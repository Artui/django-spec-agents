from __future__ import annotations

from collections.abc import Awaitable, Callable
from contextvars import ContextVar

from django_spec_agents.persistence.types.thread_ref import ThreadRef

FIRST_RUN: ContextVar[tuple[ThreadRef, Callable[[Exception], Awaitable[bool]]] | None] = ContextVar(
    "django_spec_agents.child_sessions.first_run", default=None
)


__all__ = ["FIRST_RUN"]
