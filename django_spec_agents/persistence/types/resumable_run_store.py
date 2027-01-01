from __future__ import annotations

from datetime import timedelta
from typing import Protocol, runtime_checkable

from django.http import HttpRequest

from django_spec_agents.persistence.types.run_claim import RunClaim
from django_spec_agents.persistence.types.run_store import RunStore


@runtime_checkable
class ResumableRunStore(RunStore, Protocol):
    """A run store that resumes a parked run once and gives a claim back.

    A [`RunStore`][django_spec_agents.RunStore] with two more pieces.

    Optional: a store written against ``RunStore`` alone stays one, and a
    transport checks ``callable(getattr(store, "release", None))`` before it passes
    ``resumes=`` or calls ``release``. It reads the method itself, since a proxy that
    forwards with ``__getattr__`` fails ``isinstance`` on Python 3.12 and later. That
    check sees the method name only, so a store that defines ``release`` must also take
    ``resumes=`` on ``claim``.
    [`DefaultRunStore`][django_spec_agents.contrib.store.default_run_store.DefaultRunStore]
    is one.
    """

    async def claim(
        self,
        thread_id: str,
        run_id: str,
        *,
        request: HttpRequest,
        lease: timedelta,
        resumes: str | None = None,
    ) -> RunClaim:
        """``RunStore.claim``; with ``resumes``, won if parked on that run, or settled since.

        The condition and the claim are one conditional update, so of two
        claims resuming the same parked run exactly one wins. A refused resume
        raises [`RunNotParkedError`][django_spec_agents.RunNotParkedError],
        never answers busy, and writes nothing: the thread is running (its
        holder named), idle (unless its wait was settled), failed, parked on
        another run, or running under a lapsed lease.
        """
        ...

    async def release(self, thread_id: str, run_id: str, *, request: HttpRequest) -> bool:
        """Give back a claim ``run_id`` still holds, restoring what the claim replaced.

        The thread's status, reason, waiting record and ``last_run_id`` return
        to what they were before the claim (a holder the claim displaced reads
        as failed, interrupted), its lease and cancel are cleared, a thread no
        run had claimed reads as unknown again, and the released run's log is
        deleted, so its id may be claimed again. ``False``, with nothing
        changed, if ``run_id`` is not the thread's live holder.
        """
        ...


__all__ = ["ResumableRunStore"]
