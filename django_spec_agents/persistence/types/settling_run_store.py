from __future__ import annotations

from collections.abc import Collection
from typing import Protocol, runtime_checkable

from django.http import HttpRequest

from django_spec_agents.persistence.types.run_store import RunStore


@runtime_checkable
class SettlingRunStore(RunStore, Protocol):
    """A run store that takes the results of page tools a parked run waits on, without a run.

    A [`RunStore`][django_spec_agents.RunStore] with one more method.

    Optional: a store written against ``RunStore`` alone stays one, and a
    transport checks ``callable(getattr(store, "settle_waiting", None))`` before it
    calls ``settle_waiting``. It reads the method itself, since a proxy that
    forwards with ``__getattr__`` fails ``isinstance`` on Python 3.12 and later.
    [`DefaultRunStore`][django_spec_agents.contrib.store.default_run_store.DefaultRunStore]
    is one.
    """

    async def settle_waiting(
        self,
        thread_id: str,
        run_id: str,
        tool_call_ids: Collection[str],
        *,
        request: HttpRequest,
    ) -> bool:
        """Stop waiting on those of ``tool_call_ids`` that are page tools' calls.

        For a transport that has stored the results of calls ``run_id`` parked on. The
        store does not keep a result, so store them first.

        Only a call of kind ``external`` is dropped: an approval or a question is a
        person's to answer, so its id is passed over and the thread waits on it still.
        With no call left the thread is idle. ``last_run_id`` stays, and a store that
        takes ``resumes=`` on ``claim`` still lets ``run_id`` be resumed, once, until
        another run claims the thread.

        ``True`` if at least one call was dropped. ``False``, with nothing changed, if a
        run holds the thread, another run came last, or none of the calls is a page
        tool's that the thread waits on. It claims nothing, so a claim made at the same
        moment is not refused for it, and two callers that settle different calls
        both have theirs dropped.
        """
        ...


__all__ = ["SettlingRunStore"]
