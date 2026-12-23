from __future__ import annotations

from django.http import HttpRequest

from django_spec_agents.routines.may_write_routine import may_write_routine
from django_spec_agents.routines.routine_write_refused_error import RoutineWriteRefusedError
from django_spec_agents.routines.types.routine_policy import RoutinePolicy
from django_spec_agents.routines.types.routine_t import RoutineT


def require_write(policy: RoutinePolicy[RoutineT], request: HttpRequest, routine: RoutineT) -> None:
    """Raise `RoutineWriteRefusedError` unless `may_write_routine` admits `routine`."""
    if not may_write_routine(policy, request, routine):
        raise RoutineWriteRefusedError(
            f"The routine {routine.name!r} may not be written by this caller."
        )
