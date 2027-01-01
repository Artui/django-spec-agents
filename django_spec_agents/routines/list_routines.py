from __future__ import annotations

from django.http import HttpRequest

from django_spec_agents.routines.types.routine_policy import RoutinePolicy
from django_spec_agents.routines.types.routine_t import RoutineT
from django_spec_agents.routines.utils import decides_duties, stewarded_handles


def list_routines(policy: RoutinePolicy[RoutineT], request: HttpRequest) -> list[RoutineT]:
    """The caller's own routines, then the standing duties they may see, disabled ones too.

    The caller's own are those `visible` shows that they are the requester of: one that runs for
    someone else, a teammate's, is left out. A standing duty has no requester. When the policy
    sets `decides_standing_duties`, the caller sees each duty `visible` shows. Otherwise they see
    the duties of the agents they are steward of, whatever `visible` shows, on the model of the
    policy's `new_routine`. An anonymous caller has none.
    """
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated:
        return []
    shown = list(policy.visible(request))
    own = [routine for routine in shown if routine.requester_id == user.pk]
    if decides_duties(policy):
        return own + [routine for routine in shown if routine.requester_id is None]
    model = type(policy.new_routine(request))
    handles = stewarded_handles(model, user)
    duties = model._default_manager.filter(requester=None, actor__in=handles).order_by("pk")
    return own + list(duties)
