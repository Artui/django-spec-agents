from __future__ import annotations

from typing import Protocol, runtime_checkable

from django_spec_agents.headless.types.firing_queue import FiringQueue
from django_spec_agents.persistence.types.run_outcome import RunOutcome


@runtime_checkable
class OutcomeFiringQueue(FiringQueue, Protocol):
    """A firing queue that can say how a finished run ended.

    A [`FiringQueue`][django_spec_agents.headless.types.firing_queue.FiringQueue] with
    one more method.

    Optional: a queue written against ``FiringQueue`` alone stays one, and a reader
    checks ``callable(getattr(queue, "outcome", None))`` before it calls ``outcome``,
    treating the run as finished and no more otherwise. It reads the method itself,
    never ``isinstance``, since a proxy that forwards with ``__getattr__`` fails
    ``isinstance`` on Python 3.12 and later.
    """

    def outcome(self, run_id: str) -> RunOutcome | None:
        """How a finished run ended.

        ``None`` when it has not finished, or the queue cannot say: the run lapsed, the
        queue does not hold it, or it ran a spec whose answer has no outcome. A run that
        ended with no answer, because its body raised, is ``error``.
        """
        ...


__all__ = ["OutcomeFiringQueue"]
