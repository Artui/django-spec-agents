from __future__ import annotations

from dataclasses import replace
from decimal import Decimal
from typing import Any, TypeVar

from asgiref.sync import sync_to_async

from django_spec_agents.agent.types.agent_deps import AgentDeps
from django_spec_agents.child_sessions.first_run import FIRST_RUN
from django_spec_agents.child_sessions.report_refusal import report_refusal
from django_spec_agents.child_sessions.stored_shown_agent import stored_shown_agent
from django_spec_agents.child_sessions.types.inbound_queue import InboundQueue
from django_spec_agents.child_sessions.types.shown_charter import ShownCharter
from django_spec_agents.persistence.types.conversation import Conversation
from django_spec_agents.persistence.types.thread_ref import ThreadRef
from django_spec_agents.policy.charter.types.work_budget import WorkBudget
from django_spec_agents.types.agent_principal_kind import AGENT_PRINCIPAL_KIND
from django_spec_agents.utils import chain_pairs, chain_requester, is_standing_duty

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
    sets them, ``charter`` is what bounds the agent, and ``user`` is unchanged. A named agent
    alone, a standing duty, is run by its sponsor: ``principal`` is then the agent's own and
    ``user`` becomes ``None``. A budget in the lineage, a work item's, goes into that ``charter``
    for the thread's runs to spend together. ``principals`` is the kernel's ``PrincipalResolvers``,
    from
    [`named_agent_principals`][django_spec_agents.named_agents.named_agent_principals.named_agent_principals]
    or a work item model's ``principal_resolvers()``. ``agent_id`` and ``queue`` are the ones
    [`child_lineage_for`][django_spec_agents.child_lineage_for] takes.

    Raises the kernel's ``PrincipalUnavailable`` when ``deps.user`` is not the person the chain
    works for, or the sponsor of an agent alone, when the deps already act as someone the chain
    leaves out, and when a link may no longer act; that last refusal, or any other failed lookup,
    is first reported to the thread's parent as ``failed``. On a work item's first run the item is
    recorded as failed before that report, and one already settled or ``cancelled`` sends none.
    Raises ``ValueError`` for a chain with no ``principals``, and for an agent alone, or a budget,
    whose ``principals`` did not come from ``named_agent_principals``. Never run the thread after a
    refusal. A thread with a chain needs the ``[specs]`` extra.
    """
    record = conversation.lineage
    if record is None or not record.chain:
        return deps
    if principals is None:
        raise ValueError(
            f"Thread {conversation.thread_id!r} acts through a chain; pass principals= to "
            "act_as_stored_chain, from named_agent_principals(YourNamedAgent)."
        )
    from django_service_specs import PrincipalUnavailable  # noqa: PLC0415 - the [specs] extra

    chain = chain_pairs(record.chain)
    agents = dict(principals.resolvers).get(AGENT_PRINCIPAL_KIND)
    duty = is_standing_duty(chain)
    if (duty or record.budget is not None) and not hasattr(agents, "charter"):
        raise ValueError(
            "A named agent alone, or one whose work has a budget, needs principals= from "
            "named_agent_principals()."
        )
    await sync_to_async(_refuse_others)(deps, chain, agents)
    try:
        principal, charter = await sync_to_async(_look_up)(chain, principals, agents)
    except Exception as error:
        child = ThreadRef(conversation.thread_id, agent_id)
        known = isinstance(error, PrincipalUnavailable)
        reason = str(error) if known else "Who this work acts as could not be checked."
        first = FIRST_RUN.get()
        if first is None or first[0] != child or await first[1](error):
            named = chain[0][0] == AGENT_PRINCIPAL_KIND
            await report_refusal(
                queue,
                conversation.parent,
                child,
                deps.user,
                reason,
                agents=getattr(agents, "model", None),
                handle=chain[0][1] if named else None,
            )
        raise
    if record.budget is not None:
        work = WorkBudget(conversation.thread_id, Decimal(record.budget))
        charter = replace(charter, work=work)
    user = None if duty else deps.user
    return replace(deps, user=user, principal=principal, chain=chain, charter=charter)


def _look_up(chain: tuple[tuple[str, str], ...], principals: Any, agents: Any) -> tuple[Any, Any]:
    from django_service_specs import resolve_acting_for  # noqa: PLC0415 - the [specs] extra

    if is_standing_duty(chain):
        principal = principals.resolve(*chain[0])
    else:
        principal = resolve_acting_for(chain, principal_resolvers=principals)
    bounded = chain[0][0] == AGENT_PRINCIPAL_KIND and hasattr(agents, "charter")
    if not bounded:
        return principal, None
    charter = agents.charter(chain[0][1])
    shown = stored_shown_agent(getattr(agents, "model", None), chain[0][1])
    return principal, charter if shown is None else ShownCharter(**vars(charter), shown=shown)


def _refuse_others(deps: AgentDeps, chain: tuple[tuple[str, str], ...], agents: Any) -> None:
    from django_service_specs import PrincipalUnavailable  # noqa: PLC0415 - the [specs] extra

    person = agents.sponsor_id(chain[0][1]) if is_standing_duty(chain) else chain_requester(chain)
    if str(getattr(deps.user, "pk", None)) != person:
        raise PrincipalUnavailable("Only the person this thread works for may run it.")
    if deps.principal is not None:
        held = chain_pairs(deps.chain)
        if not held or not set(held) <= set(chain):
            raise PrincipalUnavailable("This run acts as someone its thread's chain leaves out.")


__all__ = ["act_as_stored_chain"]
