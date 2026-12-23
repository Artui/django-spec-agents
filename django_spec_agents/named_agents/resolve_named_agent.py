from __future__ import annotations

from typing import Any

from django.core.exceptions import ImproperlyConfigured, ObjectDoesNotExist
from django_service_specs import PrincipalUnavailable, is_deactivated

from django_spec_agents.named_agents.abstract_named_agent import AbstractNamedAgent
from django_spec_agents.named_agents.utils import sponsor_answers


def resolve_named_agent(model: type[AbstractNamedAgent], handle: str) -> Any:
    """The principal the named agent `handle` acts as, looked up now.

    Raises the kernel's `PrincipalUnavailable` when no agent has the handle, it is disabled, its
    sponsor is missing or deactivated, the policy's `sponsor_valid` answers false, or its
    identity names no one or someone deactivated. That refusal is terminal: nothing falls back
    to the agent's own grants, nor to the sponsor's. Raises `ImproperlyConfigured` when `model`
    brings no policy or no identity resolver. It queries, so async code calls it through
    `sync_to_async`. Needs the `[specs]` extra.
    """
    policy, identities = model.agent_policy(), model.identity_resolver()
    if policy is None or identities is None:
        raise ImproperlyConfigured(
            f"{model._meta.label} resolves no agent: agent_policy() and identity_resolver() "
            "must both return one."
        )
    agent = model._default_manager.filter(handle=handle).first()
    if agent is None:
        raise PrincipalUnavailable(f"No named agent has the handle {handle!r}.")
    if not agent.enabled:
        raise PrincipalUnavailable(f"The named agent {handle!r} is disabled.")
    if not sponsor_answers(agent):
        raise PrincipalUnavailable(f"The named agent {handle!r} has no sponsor who may answer.")
    try:
        principal = identities.principal_for(agent)
    except ObjectDoesNotExist as error:
        raise PrincipalUnavailable(f"The named agent {handle!r} has no identity.") from error
    if principal is None or is_deactivated(principal):
        raise PrincipalUnavailable(f"The named agent {handle!r} has no identity that may act.")
    return principal
