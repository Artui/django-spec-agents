from __future__ import annotations

from django.http import HttpRequest

from django_spec_agents.routines.require_write import require_write
from django_spec_agents.routines.routine_write_refused_error import RoutineWriteRefusedError
from django_spec_agents.routines.types.routine_policy import RoutinePolicy
from django_spec_agents.routines.types.routine_t import RoutineT


def pause_routine(
    policy: RoutinePolicy[RoutineT], request: HttpRequest, routine: RoutineT
) -> RoutineT:
    """Disable `routine`, if `may_write_routine` admits it, keeping its prompt, schedule and grant.

    `next_fire_at` clears, so the sweep skips it until an update enables it again. That
    is asked of the row as stored and of the result; a refusal leaves `routine` as it was and
    raises `RoutineWriteRefusedError`.
    """
    require_write(policy, request, routine)
    stored = (routine.enabled, routine.next_fire_at)
    routine.enabled = False
    routine.next_fire_at = None
    try:
        require_write(policy, request, routine)
    except RoutineWriteRefusedError:
        routine.enabled, routine.next_fire_at = stored
        raise
    routine.save()
    return routine
