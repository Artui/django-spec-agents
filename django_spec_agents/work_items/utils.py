from __future__ import annotations

from typing import Any

from django.db import router
from django_service_specs import PrincipalUnavailable

from django_spec_agents.types.user_principal_kind import USER_PRINCIPAL_KIND
from django_spec_agents.utils import chain_pairs, is_standing_duty
from django_spec_agents.work_items.abstract_work_item import AbstractWorkItem
from django_spec_agents.work_items.work_refused_error import WorkRefusedError


def written_rows(model: type[AbstractWorkItem]) -> Any:
    """The model's rows where they are written: a replica behind would answer for an old state."""
    return model._default_manager.using(router.db_for_write(model))


def authorize_chain(
    model: type[AbstractWorkItem], chain: tuple[tuple[str, str], ...], agent_id: str | None
) -> tuple[str, Any]:
    """The configuration the chain's agent runs, and who answers for the work, once all may act."""
    agents = model.named_agent_model()
    assert agents is not None
    resolvers = model.principal_resolvers()
    known = {USER_PRINCIPAL_KIND, *dict(resolvers.resolvers)}
    if unknown := sorted({kind for kind, _ in chain} - known):
        raise WorkRefusedError("principal", f"No principal has the kind {unknown[0]!r} here.")
    try:
        principals = [resolvers.resolve(kind, key) for kind, key in chain]
        agent = agents._default_manager.get(handle=chain[0][1])
    except (PrincipalUnavailable, agents.DoesNotExist) as error:
        raise WorkRefusedError("principal", str(error)) from error
    if agent_id is not None and agent.agent_id != agent_id:
        raise WorkRefusedError("agent", f"{agent.handle!r} does not run {agent_id!r}.")
    if is_standing_duty(chain):
        if not agent.charter_tools:
            raise WorkRefusedError("charter", f"The charter of {agent.handle!r} permits no tool.")
        return agent.agent_id, agent.sponsor
    policy = agents.agent_policy()
    assert policy is not None
    if not policy.can_delegate(principals[1:], agent):
        raise WorkRefusedError("can_delegate", f"{agent.handle!r} takes no work from this chain.")
    return agent.agent_id, principals[-1]


def run_chain(deps: Any) -> tuple[tuple[str, str], ...]:
    """The links a run hands work on with: its own chain, or its signed-in user alone."""
    user, chain = deps.user, chain_pairs(getattr(deps, "chain", ()))
    if not getattr(user, "is_authenticated", False):
        raise WorkRefusedError("principal", "Handing work on needs a signed-in user.")
    person = (USER_PRINCIPAL_KIND, str(user.pk))
    if not chain and getattr(deps, "principal", None) is None:
        return (person,)
    if not chain or chain[-1] != person:
        raise WorkRefusedError("principal", "This run does not act for its own user.")
    return chain
