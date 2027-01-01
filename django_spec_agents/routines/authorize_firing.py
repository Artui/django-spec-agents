from __future__ import annotations

from typing import Any

from django.core.exceptions import ImproperlyConfigured

from django_spec_agents.routines.abstract_routine import AbstractRoutine
from django_spec_agents.routines.routine_firing_refused_error import RoutineFiringRefusedError
from django_spec_agents.routines.types.routine_policy import RoutinePolicy
from django_spec_agents.utils import sync_answer


def authorize_firing(policy: RoutinePolicy[Any], routine: AbstractRoutine) -> Any:
    """The user to enqueue `routine`'s firing as, once every link of its chain may act now.

    That is its `thread_owner()`: the requester, or the steward of a standing duty's agent. The
    sweep and the firing spec both call it, and so should anything else that fires a routine.

    Raises `RoutineFiringRefusedError` when the routine names neither an actor nor a requester,
    when the policy's `can_run` refuses the chain, and, for a routine with an `actor`, when the
    agent or the requester may not act now, when the agent runs another configuration than
    `agent_id`, when its policy's `can_delegate` refuses the requester, or when a standing duty's
    charter permits no tool. A missing or refused agent is never left out of the chain. Raises
    `ImproperlyConfigured` for an `actor` on a model with no `named_agent_model()`. A routine
    with an `actor` needs the `[specs]` extra.

    A `RoutineFiringSkippedError` that `can_run` raises passes through. It is a
    `RoutineFiringRefusedError` too, so catch it first where a refusal turns the routine off.
    """
    if routine.actor:
        principals = _named_agent_chain(routine)
    elif routine.requester_id is not None:
        principals = (routine.requester,)
    else:
        raise RoutineFiringRefusedError("It names neither an actor nor a requester.")
    if not sync_answer(policy.can_run(principals, routine)):
        raise RoutineFiringRefusedError("Its principal may no longer run it.")
    return routine.thread_owner()


def _named_agent_chain(routine: AbstractRoutine) -> tuple[Any, ...]:
    """The principals of a routine with an actor, the agent first."""
    from django_service_specs import PrincipalUnavailable  # noqa: PLC0415 - the [specs] extra

    from django_spec_agents.named_agents.named_agent_principals import (  # noqa: PLC0415 - the [specs] extra
        named_agent_principals,
    )

    agents = routine.named_agent_model()
    if agents is None:
        raise ImproperlyConfigured(
            f"{routine._meta.label} has a routine with an actor and no named_agent_model()."
        )
    resolvers, handle = named_agent_principals(agents), routine.actor
    try:
        principals = tuple(resolvers.resolve(kind, key) for kind, key in routine.get_chain())
        agent = agents._default_manager.get(handle=handle)
    except (PrincipalUnavailable, agents.DoesNotExist) as error:
        raise RoutineFiringRefusedError(str(error)) from error
    if agent.agent_id != routine.agent_id:
        raise RoutineFiringRefusedError(f"{handle!r} does not run {routine.agent_id!r}.")
    if routine.requester_id is None:
        if not agent.charter_tools:
            raise RoutineFiringRefusedError(f"The charter of {handle!r} permits no tool.")
        return principals
    delegation = agents.agent_policy()
    assert delegation is not None
    if not sync_answer(delegation.can_delegate(principals[1:], agent)):
        raise RoutineFiringRefusedError(f"{handle!r} takes no work from its requester.")
    return principals
