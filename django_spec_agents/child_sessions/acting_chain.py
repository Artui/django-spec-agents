from __future__ import annotations

from dataclasses import KW_ONLY, dataclass
from typing import Any

from django.core.exceptions import ImproperlyConfigured
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.tools import RunContext

from django_spec_agents.utils import chain_pairs, chain_requester


@dataclass
class ActingChain(AbstractCapability[Any]):
    """Refuses a run whose deps do not already act as its thread's stored chain.

    It changes nothing. Before the first step it checks that ``ctx.deps.chain`` holds exactly
    these links, that ``ctx.deps.principal`` has as many, and that ``ctx.deps.user`` is the person
    at their end. A run that fails one is refused with ``ImproperlyConfigured``: its transport did
    not run with the deps that
    [`act_as_stored_chain`][django_spec_agents.child_sessions.act_as_stored_chain.act_as_stored_chain]
    returns, and it would act as the person alone.
    """

    chain: tuple[tuple[str, str], ...]
    _: KW_ONLY
    id: str | None = "acting_chain"

    async def for_run(self, ctx: RunContext[Any]) -> AbstractCapability[Any]:
        deps = ctx.deps
        links = getattr(getattr(deps, "principal", None), "chain", ())
        if (
            chain_pairs(getattr(deps, "chain", ())) != self.chain
            or len(links) != len(self.chain)
            or str(getattr(deps.user, "pk", None)) != chain_requester(self.chain)
        ):
            raise ImproperlyConfigured(
                "This run does not act as its thread's stored chain. Run it with the deps that "
                "act_as_stored_chain(deps, conversation, ...) returns, called before agent.run."
            )
        return self


__all__ = ["ActingChain"]
