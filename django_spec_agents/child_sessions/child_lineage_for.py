from __future__ import annotations

from typing import Any

from pydantic_ai.capabilities import AbstractCapability

from django_spec_agents.child_sessions.acting_chain import ActingChain
from django_spec_agents.child_sessions.child_lineage import ChildLineage
from django_spec_agents.child_sessions.child_report import ChildReport
from django_spec_agents.child_sessions.child_session_budgets import child_session_budgets
from django_spec_agents.child_sessions.types.child_session_spend import ChildSessionSpend
from django_spec_agents.child_sessions.types.inbound_queue import InboundQueue
from django_spec_agents.persistence.types.conversation import Conversation
from django_spec_agents.policy.charter.charter_guard import CharterGuard
from django_spec_agents.utils import chain_pairs


def child_lineage_for(
    conversation: Conversation,
    *,
    agent_id: str,
    owner: str,
    queue: InboundQueue,
    spend: ChildSessionSpend | None = None,
    user_joined: bool = False,
) -> list[AbstractCapability[Any]]:
    """The capabilities a run of a child's thread composes, rebuilt from its stored lineage.

    The same ones ``start_session`` gave its first run: the parent's tool bounds, the
    report on settle, and, with ``spend``, the tree and day budgets. ``agent_id`` is the
    child's mount and ``owner`` its user's id; a thread with no stored lineage gets none.
    ``user_joined`` is passed to the report, for a run the user joined in the child's thread.

    A thread whose lineage has a chain also gets
    [`ActingChain`][django_spec_agents.child_sessions.acting_chain.ActingChain], whether or not
    it still has a parent. That refuses a run whose deps did not come from
    [`act_as_stored_chain`][django_spec_agents.child_sessions.act_as_stored_chain.act_as_stored_chain],
    so none goes on as the person alone. It also gets the ``CharterGuard`` that holds the run to
    its agent's charter.
    """
    record, parent = conversation.lineage, conversation.parent
    if record is None or (parent is None and not record.chain):
        return []
    capabilities: list[AbstractCapability[Any]] = []
    if record.chain:
        capabilities.append(ActingChain(chain_pairs(record.chain)))
        capabilities.append(CharterGuard(id="thread_charter"))
    tools = None if record.tools is None else frozenset(record.tools)
    capabilities.append(
        ChildLineage(record.root, parent, record.depth, tools, frozenset(record.gated))
    )
    if parent is not None:
        capabilities.append(ChildReport(parent, agent_id, queue, user_joined=user_joined))
    if spend is not None:
        capabilities.extend(child_session_budgets(spend, record.root, owner))
    return capabilities


__all__ = ["child_lineage_for"]
