from __future__ import annotations

from functools import partial

from django_service_specs import DEFAULT_PRINCIPAL_RESOLVERS, PrincipalResolvers

from django_spec_agents.named_agents.abstract_named_agent import AbstractNamedAgent
from django_spec_agents.named_agents.resolve_named_agent import resolve_named_agent
from django_spec_agents.types.agent_principal_kind import AGENT_PRINCIPAL_KIND


def named_agent_principals(
    model: type[AbstractNamedAgent],
    *,
    principal_resolvers: PrincipalResolvers = DEFAULT_PRINCIPAL_RESOLVERS,
) -> PrincipalResolvers:
    """`principal_resolvers` with `model`'s agents under the kind `"agent"`, by handle.

    Pass it to the kernel's `resolve_acting_for` to turn the pairs of `AgentDeps.chain` back
    into principals in a worker. Each agent goes through `resolve_named_agent`, so a disabled
    agent or a sponsor who lost access refuses there too. Needs the `[specs]` extra.
    """
    return principal_resolvers.extend(**{AGENT_PRINCIPAL_KIND: partial(resolve_named_agent, model)})
