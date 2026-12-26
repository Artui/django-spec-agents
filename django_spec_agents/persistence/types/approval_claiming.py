from __future__ import annotations

from datetime import timedelta
from typing import Protocol, runtime_checkable


@runtime_checkable
class ApprovalClaiming(Protocol):
    """A step store that hands the approval of a tool call to one run only.

    An approval is named by the run that asked for it and the call it is about. A call that
    asks again asks in another run, so it is another approval.

    Optional: a ``StepStore`` without these methods stays one, and a transport checks
    ``callable(getattr(store, "claim_approval", None))`` before it claims. It checks
    ``reopen_approval`` in the same way on its own, since a store may have only the other
    three. It reads the method itself, since a proxy that forwards with ``__getattr__`` fails
    ``isinstance`` on Python 3.12 and later.
    [`DefaultStepStore`][django_spec_agents.contrib.store.default_step_store.DefaultStepStore]
    is one.

    A store that records nothing for its caller answers ``True`` from every method, so the
    approval runs as it does on a store without them.
    """

    async def claim_approval(
        self, *, run_id: str, tool_call_id: str, claimed_by: str, lease: timedelta
    ) -> bool:
        """Whether the run ``claimed_by`` now holds the approval ``run_id`` asked for.

        ``True`` where the approval was free, was held under a lease that has passed, or was
        already this run's, whose lease is then renewed. ``False``, with nothing changed,
        where another run holds it or it is settled. Of two runs that claim at the same
        moment exactly one is answered ``True``. Two requests that give one ``claimed_by``
        are one run here, so a caller refuses a run id that is in use before it claims.
        """
        ...

    async def release_approval(self, *, run_id: str, tool_call_id: str, claimed_by: str) -> bool:
        """Give the approval back, so that any run can claim it again.

        For a run that ends before the call starts. ``False``, with nothing changed, if
        ``claimed_by`` does not hold it or has settled it.
        """
        ...

    async def settle_approval(self, *, run_id: str, tool_call_id: str, claimed_by: str) -> bool:
        """Record that the approval is answered, so that no run can claim it again.

        For a call about to run, and for one that was denied: a claim alone lapses, and the
        same approval could then be given a second answer. ``False``, with nothing changed,
        if ``claimed_by`` does not hold it: another run took it, so the caller must not run
        the call. Settling again is ``True``, and a run whose lease
        has passed still holds the approval until another run claims it.
        """
        ...

    async def reopen_approval(self, *, run_id: str, tool_call_id: str, claimed_by: str) -> bool:
        """Give the approval back even if it is settled, so that any run can claim it again.

        Only for a call that was approved and that the run knows never started, as when the
        run is stopped while it settles. After the call has started, this lets it run a second
        time; after a denial, it lets the denied call be approved. ``False``, with nothing
        changed, if ``claimed_by`` does not hold the approval.

        It frees a claim that is not settled too, so a ``settle_approval`` that lands later
        must find that ``claimed_by`` holds nothing, and change nothing. So a run that reopened
        does not claim again under the same ``claimed_by``. If this raises, the approval may
        still be settled, and the caller calls it again.
        """
        ...


__all__ = ["ApprovalClaiming"]
