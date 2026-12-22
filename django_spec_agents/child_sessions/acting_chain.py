from __future__ import annotations

from dataclasses import KW_ONLY, dataclass
from typing import Any

from asgiref.sync import sync_to_async
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.tools import RunContext

from django_spec_agents.utils import chain_pairs, chain_requester


@dataclass
class ActingChain(AbstractCapability[Any]):
    """Makes a run act as a stored chain: every link is looked up again as the run starts.

    It sets ``ctx.deps.principal`` and ``ctx.deps.chain`` before the run's first step. The run is
    refused with the kernel's ``PrincipalUnavailable`` when a link may no longer act, when
    its user is not the person the chain works for, and when its deps already act as someone
    the chain does not name. Needs the ``[specs]`` extra.
    """

    chain: tuple[tuple[str, str], ...]
    principals: Any
    _: KW_ONLY
    id: str | None = "acting_chain"

    async def for_run(self, ctx: RunContext[Any]) -> AbstractCapability[Any]:
        await sync_to_async(self._act)(ctx.deps)
        return self

    def _act(self, deps: Any) -> None:
        from django_service_specs import PrincipalUnavailable, resolve_acting_for

        if str(getattr(deps.user, "pk", None)) != chain_requester(self.chain):
            raise PrincipalUnavailable("Only the person this thread works for may run it.")
        if getattr(deps, "principal", None) is not None:
            held = chain_pairs(getattr(deps, "chain", ()))
            if not held or not set(held) <= set(self.chain):
                raise PrincipalUnavailable(
                    "This run acts as someone its thread's chain leaves out."
                )
        deps.principal = resolve_acting_for(self.chain, principal_resolvers=self.principals)
        deps.chain = self.chain


__all__ = ["ActingChain"]
