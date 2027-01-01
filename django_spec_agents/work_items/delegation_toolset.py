from __future__ import annotations

from dataclasses import replace
from typing import Any

from asgiref.sync import sync_to_async
from pydantic_ai.tools import RunContext, ToolDefinition
from pydantic_ai.toolsets import FunctionToolset

from django_spec_agents.child_sessions.stored_shown_agent import stored_shown_agent
from django_spec_agents.child_sessions.types.child_session_receipt import ChildSessionReceipt
from django_spec_agents.child_sessions.types.child_session_refusal import ChildSessionRefusal
from django_spec_agents.child_sessions.utils import current_lineage
from django_spec_agents.persistence.types.child_lineage_record import ChildLineageRecord
from django_spec_agents.persistence.types.thread_ref import ThreadRef
from django_spec_agents.utils import is_impersonation
from django_spec_agents.work_items.abstract_work_item import AbstractWorkItem
from django_spec_agents.work_items.hand_on import hand_on
from django_spec_agents.work_items.types.work_source import WorkSource


class DelegationToolset(FunctionToolset[Any]):
    """One tool, `delegate_to`: hand a task to a named agent the person mentioned.

    It is offered only in a run whose `ctx.deps.mentioned_agents` names someone, never in one
    logged in as somebody else, and refuses any other handle. The work becomes an item of
    `work_items` with the agent in front of the run's chain, runs in a thread of its own and
    reports back to this one. In a child session it keeps the child's bounds: the tools its parent
    gated stay gated, and its tools are the only ones.
    `agent_id` is this mount's, the scope of its threads. The tool answers with a
    [`ChildSessionReceipt`][django_spec_agents.child_sessions.types.child_session_receipt.ChildSessionReceipt],
    or a
    [`ChildSessionRefusal`][django_spec_agents.child_sessions.types.child_session_refusal.ChildSessionRefusal]
    the model can read, and then nothing is queued. Needs the `[specs]` extra.
    """

    def __init__(self, agent_id: str, *, work_items: type[AbstractWorkItem]) -> None:
        super().__init__(id="delegation")
        self._agent_id = agent_id
        self._work_items = work_items
        self.add_function(self.delegate_to, name="delegate_to", prepare=_offer_when_mentioned)

    async def delegate_to(
        self, ctx: RunContext[Any], handle: str, task: str
    ) -> ChildSessionReceipt | ChildSessionRefusal:
        """Hand a task to an agent the user mentioned, which works on its own and reports back.

        Args:
            handle: The mentioned agent's handle, without the `@`.
            task: The task, complete in itself: the agent sees nothing of this conversation.
        """
        mentioned = ctx.deps.mentioned_agents
        if handle not in mentioned:
            known = ", ".join(mentioned)
            return ChildSessionRefusal("handle", f"{handle!r} was not mentioned; only: {known}")
        here, lineage = ThreadRef(str(ctx.conversation_id), self._agent_id), current_lineage(ctx)
        placed = ChildLineageRecord(here, 1, None)
        if lineage is not None:
            tools = None if lineage.tools is None else sorted(lineage.tools)
            gated = sorted(lineage.gated)
            placed = ChildLineageRecord(lineage.root, lineage.depth + 1, tools, gated)
        answer = await sync_to_async(hand_on)(
            self._work_items,
            ctx.deps,
            handle,
            task,
            source=WorkSource.AGENT if getattr(ctx.deps, "chain", ()) else WorkSource.CHAT,
            parent=here,
            lineage=placed,
            parent_run_id=ctx.run_id,
        )
        # Not in `hand_on`, which `start_session` also uses, for a child nobody mentioned.
        if not isinstance(answer, ChildSessionReceipt):
            return answer
        shown = await sync_to_async(stored_shown_agent)(
            self._work_items.named_agent_model(), handle
        )
        name = None if shown is None else shown.shown_name
        return replace(answer, handle=handle, shown_name=name)


async def _offer_when_mentioned(
    ctx: RunContext[Any], tool_def: ToolDefinition
) -> ToolDefinition | None:
    if is_impersonation(getattr(ctx.deps, "principal", None)):
        return None
    return tool_def if getattr(ctx.deps, "mentioned_agents", ()) else None
