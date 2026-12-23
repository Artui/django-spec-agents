from __future__ import annotations

from dataclasses import replace
from typing import TypeVar

from django_service_specs import ActingFor, PrincipalUnavailable

from django_spec_agents.agent.types.agent_deps import AgentDeps
from django_spec_agents.named_agents.abstract_named_agent import AbstractNamedAgent
from django_spec_agents.named_agents.resolve_named_agent import resolve_named_agent
from django_spec_agents.named_agents.utils import charter_of
from django_spec_agents.types.agent_principal_kind import AGENT_PRINCIPAL_KIND

DepsT = TypeVar("DepsT", bound=AgentDeps)


def act_as_named_agent(deps: DepsT, model: type[AbstractNamedAgent], handle: str) -> DepsT:
    """A copy of `deps` for a run as the named agent `handle`, working for `deps.user`.

    `principal` becomes the kernel's `ActingFor`, the agent first and the user last, so a spec
    runs only where both may run it, and `chain` the same links as `(kind, identifier)` pairs.
    `user` is unchanged, and `charter` holds the agent's spend ceilings. Deps that already act
    through a chain keep every link behind the new one, so handing work on can only narrow it.

    Raises the kernel's `PrincipalUnavailable` when the agent does not resolve
    (`resolve_named_agent`), and when `deps.user` is missing or anonymous: an agent does not act
    on its own grants for someone unknown. Raises `ValueError` for deps with a `principal` and
    no `chain`, whose links cannot be named. It queries, so async code calls it through
    `sync_to_async`. Needs the `[specs]` extra.
    """
    user = deps.user
    if user is None or not getattr(user, "is_authenticated", True):
        raise PrincipalUnavailable(f"The named agent {handle!r} has no one to act for.")
    if deps.principal is None:
        links, pairs = (user,), (("user", str(user.pk)),)
    elif deps.chain:
        held = deps.principal
        links = held.chain if isinstance(held, ActingFor) else (held,)
        pairs = deps.chain
    else:
        raise ValueError("These deps carry a principal with no chain, so its links have no names.")
    agent = resolve_named_agent(model, handle)
    return replace(
        deps,
        principal=ActingFor((agent, *links)),
        chain=((AGENT_PRINCIPAL_KIND, handle), *pairs),
        charter=charter_of(model, handle),
    )
