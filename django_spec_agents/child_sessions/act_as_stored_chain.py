from __future__ import annotations

from dataclasses import replace
from typing import Any, TypeVar

from asgiref.sync import sync_to_async

from django_spec_agents.agent.types.agent_deps import AgentDeps
from django_spec_agents.child_sessions.report_refusal import report_refusal
from django_spec_agents.child_sessions.types.inbound_queue import InboundQueue
from django_spec_agents.persistence.types.conversation import Conversation
from django_spec_agents.persistence.types.thread_ref import ThreadRef
from django_spec_agents.utils import chain_pairs, chain_requester

DepsT = TypeVar("DepsT", bound=AgentDeps)


async def act_as_stored_chain(
    deps: DepsT,
    conversation: Conversation,
    *,
    agent_id: str,
    queue: InboundQueue,
    principals: Any = None,
) -> DepsT:
    """A copy of ``deps`` for a run of ``conversation`` as the chain its lineage stores.

    A transport calls it on every run of every thread, once the run has claimed the thread and
    before ``agent.run``, and runs with what it returns. It must come before the run: pydantic-ai
    prepares a run's capabilities side by side, so a memory capability would already have picked
    the person's memory by the time another capability changed the deps. A thread whose lineage
    has no chain gets ``deps`` back as they are.

    Every link is looked up again, now. ``principal`` becomes the kernel's ``ActingFor`` and
    ``chain`` the stored links, as
    [`act_as_named_agent`][django_spec_agents.named_agents.act_as_named_agent.act_as_named_agent]
    sets them, and ``user`` is unchanged. ``principals`` is the kernel's ``PrincipalResolvers``,
    from
    [`named_agent_principals`][django_spec_agents.named_agents.named_agent_principals.named_agent_principals]
    or a work item model's ``principal_resolvers()``. ``agent_id`` and ``queue`` are the ones
    [`child_lineage_for`][django_spec_agents.child_lineage_for] takes.

    Raises the kernel's ``PrincipalUnavailable`` when ``deps.user`` is not the person the chain
    works for, when the deps already act as someone the chain leaves out, and when a link may
    no longer act; that last refusal, or any other failed lookup, is first reported to the
    thread's parent as ``failed``. Raises ``ValueError`` for a chain with no ``principals``.
    Never run the thread after a refusal. A thread with a chain needs the ``[specs]`` extra.
    """
    record = conversation.lineage
    if record is None or not record.chain:
        return deps
    if principals is None:
        raise ValueError(
            f"Thread {conversation.thread_id!r} acts through a chain; pass principals= to "
            "act_as_stored_chain, from named_agent_principals(YourNamedAgent)."
        )
    from django_service_specs import PrincipalUnavailable, resolve_acting_for  # noqa: PLC0415 - the [specs] extra

    chain = chain_pairs(record.chain)
    await sync_to_async(_refuse_others)(deps, chain)
    try:
        principal = await sync_to_async(resolve_acting_for)(chain, principal_resolvers=principals)
    except Exception as error:
        child = ThreadRef(conversation.thread_id, agent_id)
        known = isinstance(error, PrincipalUnavailable)
        reason = str(error) if known else "Who this work acts as could not be checked."
        await report_refusal(queue, conversation.parent, child, deps.user, reason)
        raise
    return replace(deps, principal=principal, chain=chain)


def _refuse_others(deps: AgentDeps, chain: tuple[tuple[str, str], ...]) -> None:
    from django_service_specs import PrincipalUnavailable  # noqa: PLC0415 - the [specs] extra

    if str(getattr(deps.user, "pk", None)) != chain_requester(chain):
        raise PrincipalUnavailable("Only the person this thread works for may run it.")
    if deps.principal is not None:
        held = chain_pairs(deps.chain)
        if not held or not set(held) <= set(chain):
            raise PrincipalUnavailable("This run acts as someone its thread's chain leaves out.")


__all__ = ["act_as_stored_chain"]
