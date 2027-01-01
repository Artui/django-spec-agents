from __future__ import annotations

from typing import Any

from django.http import HttpRequest

from django_spec_agents.routines.abstract_routine import AbstractRoutine
from django_spec_agents.routines.types.routine_policy import RoutinePolicy
from django_spec_agents.routines.utils import decides_duties, sponsored_handles
from django_spec_agents.utils import sync_answer


def may_write_routine(
    policy: RoutinePolicy[Any], request: HttpRequest, routine: AbstractRoutine
) -> bool:
    """Whether the caller may write `routine`: ask this, never the policy's `can_write` alone.

    A routine with a requester is `can_write`'s to decide. So is a standing duty, one with no
    requester, when the policy sets `decides_standing_duties`; otherwise only its agent's sponsor
    may write it, and `can_write` is not asked. Every write function here goes through it.
    """
    if routine.requester_id is not None or decides_duties(policy):
        return sync_answer(policy.can_write(request, routine))
    return routine.actor in sponsored_handles(type(routine), getattr(request, "user", None))
