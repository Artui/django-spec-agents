from __future__ import annotations

from dataclasses import KW_ONLY, dataclass
from typing import Any

from django.core.exceptions import ImproperlyConfigured
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.tools import RunContext

from django_spec_agents.utils import chain_pairs, chain_requester, is_standing_duty


@dataclass
class ActingChain(AbstractCapability[Any]):
    """Refuses a run whose deps do not already act as its thread's stored chain.

    It changes nothing. Before the first step it checks that ``ctx.deps.chain`` holds exactly
    these links, that ``ctx.deps.principal`` has as many, and that its last link and
    ``ctx.deps.user`` are both the person at their end. For a named agent alone it checks that
    the principal has no links and that there is no user. A run that fails one is refused
    with ``ImproperlyConfigured``: its transport did not run with the deps that
    [`act_as_stored_chain`][django_spec_agents.child_sessions.act_as_stored_chain.act_as_stored_chain]
    returns, and it would act as the person alone.
    """

    chain: tuple[tuple[str, str], ...]
    _: KW_ONLY
    id: str | None = "acting_chain"

    async def for_run(self, ctx: RunContext[Any]) -> AbstractCapability[Any]:
        deps = ctx.deps
        principal = getattr(deps, "principal", None)
        links: tuple[Any, ...] = getattr(principal, "chain", ())
        person = chain_requester(self.chain)
        if is_standing_duty(self.chain):
            acts = principal is not None and not links and deps.user is None
        else:
            acts = (
                len(links) == len(self.chain)
                and str(getattr(links[-1], "pk", None)) == person
                and str(getattr(deps.user, "pk", None)) == person
            )
        if chain_pairs(getattr(deps, "chain", ())) != self.chain or not acts:
            raise ImproperlyConfigured(
                "This run does not act as its thread's stored chain. Run it with the deps that "
                "act_as_stored_chain(deps, conversation, ...) returns, called before agent.run."
            )
        return self


__all__ = ["ActingChain"]
