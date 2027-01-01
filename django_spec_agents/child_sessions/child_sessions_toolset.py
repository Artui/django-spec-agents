from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from asgiref.sync import sync_to_async
from django.db.models import Model
from django.http import HttpRequest
from pydantic_ai import CallDeferred
from pydantic_ai.tools import RunContext, ToolDefinition
from pydantic_ai.toolsets import FunctionToolset

from django_spec_agents.child_sessions.child_session_budgets import child_session_budgets
from django_spec_agents.child_sessions.shown_agent_for import shown_agent_for
from django_spec_agents.child_sessions.types.child_session import ChildSession
from django_spec_agents.child_sessions.types.child_session_index import ChildSessionIndex
from django_spec_agents.child_sessions.types.child_session_limits import ChildSessionLimits
from django_spec_agents.child_sessions.types.child_session_receipt import ChildSessionReceipt
from django_spec_agents.child_sessions.types.child_session_refusal import ChildSessionRefusal
from django_spec_agents.child_sessions.types.child_session_spend import ChildSessionSpend
from django_spec_agents.child_sessions.types.inbound_kind import InboundKind
from django_spec_agents.child_sessions.types.inbound_queue import InboundQueue
from django_spec_agents.child_sessions.utils import current_lineage, shown_keys
from django_spec_agents.headless.types.headless_runner import HeadlessRunner
from django_spec_agents.persistence.types.child_lineage_record import ChildLineageRecord
from django_spec_agents.persistence.types.thread_ref import ThreadRef
from django_spec_agents.types.connector_metadata_key import CONNECTOR_METADATA_KEY

_START_DESCRIPTION = (
    "Start a child session on another agent, which runs in its own thread and reports back."
)


class ChildSessionsToolset(FunctionToolset[Any]):
    """Tools to start, list, check, message, answer and cancel child sessions; a child asks.

    ``start_session`` starts a child on one of ``agents`` (an id to a description the
    model reads) through ``runner``, as the run's own user, and returns a
    [`ChildSessionReceipt`][django_spec_agents.child_sessions.types.child_session_receipt.ChildSessionReceipt]
    naming its thread. ``list_tasks``, ``check_task``, ``message_task``, ``answer_task``
    and ``cancel_task`` keep upstream ``TaskControl``'s names, so a mount carrying both is
    refused by pydantic-ai's duplicate-name check; ``ask_parent`` is offered in a child
    only, and parks it as waiting on a question.

    Needs the ``[harness]`` extra. Starts run one at a time, so each reads the index
    after the last; an anonymous run is refused. A start passes the runner ``lineage=``
    alone, from which it composes
    [`child_lineage_for`][django_spec_agents.child_lineage_for]; with ``spend``, an
    exhausted budget refuses it first. Each limit in ``limits`` refuses a start with a
    [`ChildSessionRefusal`][django_spec_agents.child_sessions.types.child_session_refusal.ChildSessionRefusal].

    The run's thread is ``ctx.conversation_id`` and its request is
    ``ctx.deps.call_context["request"]``, as a transport's default deps put it there.

    A run with a chain, a named agent's, starts named agents only. ``named_agents`` maps an id in
    ``agents`` to the handle of the agent it starts there, and ``work_items`` is the
    [`AbstractWorkItem`][django_spec_agents.work_items.AbstractWorkItem] model the start is
    queued as, with that agent in front of the run's chain. An id with no handle is refused, and
    so is an agent that may not act, that runs another ``agent_id``, whose policy's
    ``can_delegate`` answers false, or that would make the chain too long; nothing is queued. An
    item that still waits for its worker counts against the limits, reads as running and can be
    cancelled, but takes no message or answer until its thread has a conversation. Both arguments
    are ignored in a run with no chain, and a run with a ``principal`` and no chain starts nothing.
    They need the ``[specs]`` extra.
    """

    def __init__(
        self,
        agent_id: str,
        *,
        agents: dict[str, str],
        runner: HeadlessRunner,
        index: ChildSessionIndex,
        queue: InboundQueue,
        limits: ChildSessionLimits,
        spend: ChildSessionSpend | None = None,
        named_agents: Mapping[str, str] | None = None,
        work_items: type[Model] | None = None,
    ) -> None:
        import pydantic_ai_harness.sub_agents  # noqa: F401, PLC0415 - the [harness] extra

        if named_agents and work_items is None:
            raise ValueError("named_agents needs work_items, the model their work is queued as")
        if unknown := set(named_agents or ()) - set(agents):
            raise ValueError(f"named_agents maps ids that agents does not list: {sorted(unknown)}")
        super().__init__(id="child_sessions")
        self._agent_id = agent_id
        self._agents = dict(agents)
        self._runner = runner
        self._index = index
        self._queue = queue
        self._limits = limits
        self._spend = spend
        self._named_agents = dict(named_agents or {})
        self._queued = None if work_items is None else _queued_children(work_items)
        listed = "\n".join(f"- {key}: {text}" for key, text in sorted(self._agents.items()))
        self.add_function(
            self.start_session,
            name="start_session",
            description=f"{_START_DESCRIPTION}\n\nThe agents:\n{listed}",
            sequential=True,
        )
        self.add_function(self.list_tasks, name="list_tasks")
        self.add_function(self.check_task, name="check_task")
        self.add_function(self.message_task, name="message_task")
        self.add_function(self.answer_task, name="answer_task")
        self.add_function(self.cancel_task, name="cancel_task")
        self.add_function(self.ask_parent, name="ask_parent", prepare=_offer_to_children)

    async def start_session(
        self,
        ctx: RunContext[Any],
        agent: str,
        prompt: str,
        connectors: list[str] | None = None,
    ) -> ChildSessionReceipt | ChildSessionRefusal:
        """Start a child session; its description is set where the toolset is built.

        Args:
            agent: The id of the agent to start, one of those listed in this tool's description.
            prompt: The child's task, complete in itself: it sees nothing of this conversation.
            connectors: The connectors whose tools the child may use, each by the part of
                their tool names before `__`; the child gets none unless named here.
        """
        if agent not in self._agents:
            known = ", ".join(sorted(self._agents)) or "none"
            return ChildSessionRefusal("agent", f"no agent {agent!r}; the agents are: {known}")
        if not getattr(ctx.deps.user, "is_authenticated", False):
            return ChildSessionRefusal("principal", "a child session needs a signed-in user")
        chain = getattr(ctx.deps, "chain", ())
        if not chain and getattr(ctx.deps, "principal", None) is not None:
            return ChildSessionRefusal("principal", "this run acts as someone no child can name")
        request, here = _request(ctx), self._here(ctx)
        lineage = current_lineage(ctx)
        depth = 1 if lineage is None else lineage.depth + 1
        if depth > self._limits.max_depth:
            return ChildSessionRefusal("max_depth", f"a child here would be {depth} deep")
        siblings = await self._children(here, ctx.deps.user, request)
        if sum(child.live for child in siblings) >= self._limits.max_running_per_thread:
            return ChildSessionRefusal("max_running_per_thread", "this thread's children are busy")
        live = await self._index.live_count(request=request)
        if self._queued is not None:
            live += await sync_to_async(self._queued.live_count)(ctx.deps.user)
        if live >= self._limits.max_running_per_user:
            return ChildSessionRefusal("max_running_per_user", "your child sessions are busy")
        root = here if lineage is None else lineage.root
        tools, gated = _tool_names(ctx), _tool_names(ctx, "unapproved")
        remote = _connector_tools(ctx)
        passed = frozenset(n for n, prefix in remote.items() if prefix in (connectors or ()))
        tools, gated = tools - (remote.keys() - passed), gated | passed
        if self._spend is not None:
            budgets = child_session_budgets(self._spend, root, _owner(ctx))
            if refused := await _exhausted(budgets):
                return ChildSessionRefusal(refused, "the spend budget is exhausted")
        record = ChildLineageRecord(root, depth, sorted(tools), sorted(gated))
        if chain:
            handle = self._named_agents.get(agent)
            if handle is None or self._queued is None:
                return ChildSessionRefusal("agent", f"no named agent runs {agent!r} from here")
            return await sync_to_async(self._queued.start)(
                ctx.deps, handle, agent, prompt, here, record, ctx.run_id
            )
        started = await self._runner.start(
            agent,
            prompt,
            ctx.deps.user,
            timeout=self._limits.timeout,
            parent=here,
            lineage=record,
            parent_run_id=ctx.run_id,
            routine_id=None,
        )
        return ChildSessionReceipt(
            agent_id=agent, thread_id=started.thread_id, run_id=started.run_id
        )

    async def list_tasks(self, ctx: RunContext[Any]) -> list[ChildSession]:
        """List the child sessions this conversation started, and where each stands."""
        return await self._children(self._here(ctx), ctx.deps.user, _request(ctx))

    async def check_task(
        self, ctx: RunContext[Any], thread_id: str
    ) -> ChildSession | ChildSessionRefusal:
        """See where one child session stands now, without waiting for it to report.

        Args:
            thread_id: The child's thread id, from its receipt or ``list_tasks``.
        """
        child = await self._child(ctx, thread_id, _request(ctx))
        return _not_a_child(thread_id) if child is None else child

    async def message_task(
        self, ctx: RunContext[Any], thread_id: str, message: str
    ) -> str | ChildSessionRefusal:
        """Send a child session more instructions, which it reads at its next step.

        Args:
            thread_id: The child's thread id, from its receipt or ``list_tasks``.
            message: What to tell it.
        """
        return await self._send(ctx, thread_id, InboundKind.STEER, message)

    async def answer_task(
        self, ctx: RunContext[Any], thread_id: str, answer: str
    ) -> str | ChildSessionRefusal:
        """Answer the question a child session asked, so it can go on.

        Args:
            thread_id: The child's thread id, from its question or ``list_tasks``.
            answer: The answer.
        """
        return await self._send(ctx, thread_id, InboundKind.ANSWER, answer)

    async def cancel_task(self, ctx: RunContext[Any], thread_id: str) -> str | ChildSessionRefusal:
        """Cancel a child session and every session it started in turn.

        Args:
            thread_id: The child's thread id, from its receipt or ``list_tasks``.
        """
        request = _request(ctx)
        child = await self._child(ctx, thread_id, request)
        if child is None:
            return _not_a_child(thread_id)
        cancelled, asked = await self._cancel_tree(child.thread, ctx.deps.user, request)
        still = f"asked {asked} session(s) to stop, still running"
        if not asked:
            return f"cancelled {cancelled} running session(s)"
        return f"cancelled {cancelled} running session(s); {still}" if cancelled else still

    async def ask_parent(self, ctx: RunContext[Any], question: str) -> str:
        """Ask the conversation that started this one a question, and wait for its answer.

        Args:
            question: The question, complete in itself.
        """
        lineage = current_lineage(ctx)
        assert lineage is not None and lineage.parent is not None
        names = shown_keys(await shown_agent_for(ctx.deps))
        await self._queue.enqueue(
            lineage.parent,
            InboundKind.QUESTION,
            {"text": question, "question_id": ctx.tool_call_id, **names},
            request=_request(ctx),
            sender=self._here(ctx),
        )
        raise CallDeferred({"question": question}, kind="question")

    def _here(self, ctx: RunContext[Any]) -> ThreadRef:
        return ThreadRef(str(ctx.conversation_id), self._agent_id)

    async def _children(
        self, parent: ThreadRef, user: Any, request: HttpRequest
    ) -> list[ChildSession]:
        found = await self._index.children(parent, request=request)
        if self._queued is None:
            return found
        listed = {child.thread for child in found}
        return [*found, *await sync_to_async(self._queued.under)(parent, user, listed)]

    async def _child(
        self, ctx: RunContext[Any], thread_id: str, request: HttpRequest
    ) -> ChildSession | None:
        children = await self._children(self._here(ctx), ctx.deps.user, request)
        return next((c for c in children if c.thread.thread_id == thread_id), None)

    async def _send(
        self, ctx: RunContext[Any], thread_id: str, kind: InboundKind, text: str
    ) -> str | ChildSessionRefusal:
        request, here = _request(ctx), self._here(ctx)
        started = await self._index.children(here, request=request)
        thread = next((c.thread for c in started if c.thread.thread_id == thread_id), None)
        if thread is None:
            child = await self._child(ctx, thread_id, request)
            return _not_a_child(thread_id) if child is None else _not_started(child)
        await self._queue.enqueue(thread, kind, {"text": text}, request=request, sender=here)
        return f"sent to {thread_id}"

    async def _cancel_tree(
        self, thread: ThreadRef, user: Any, request: HttpRequest
    ) -> tuple[int, int]:
        cancelled = asked = 0
        for child in await self._children(thread, user, request):
            below = await self._cancel_tree(child.thread, user, request)
            cancelled, asked = cancelled + below[0], asked + below[1]
        # Marked before the runner is asked: a run that claims the thread later reads the mark.
        marked = self._queued is not None and await sync_to_async(self._queued.cancel)(thread, user)
        stopped, runs = await self._runner.cancel(thread.thread_id, user), False
        if self._queued is not None and marked:
            after_cancel = sync_to_async(self._queued.after_cancel)
            stopped, runs = await after_cancel(thread, user, stopped)
        return cancelled + stopped, asked + runs


def _queued_children(work_items: type[Any]) -> Any:
    from django_spec_agents.work_items.queued_children import (  # noqa: PLC0415 - the [specs] extra, a ready app registry
        QueuedChildren,
    )

    return QueuedChildren(work_items)


async def _offer_to_children(
    ctx: RunContext[Any], tool_def: ToolDefinition
) -> ToolDefinition | None:
    lineage = current_lineage(ctx)
    return tool_def if lineage is not None and lineage.parent is not None else None


def _request(ctx: RunContext[Any]) -> HttpRequest:
    request = getattr(ctx.deps, "call_context", {}).get("request")
    if not isinstance(request, HttpRequest):
        raise RuntimeError('child sessions need the run\'s request in call_context["request"]')
    return request


def _tool_names(ctx: RunContext[Any], kind: str | None = None) -> frozenset[str]:
    tools = (ctx.tool_manager.tools if ctx.tool_manager is not None else None) or {}
    return frozenset(n for n, t in tools.items() if kind in (None, t.tool_def.kind))


def _connector_tools(ctx: RunContext[Any]) -> dict[str, str]:
    tools = (ctx.tool_manager.tools if ctx.tool_manager is not None else None) or {}
    marked = {n: (t.tool_def.metadata or {}).get(CONNECTOR_METADATA_KEY) for n, t in tools.items()}
    return {n: marker["prefix"] for n, marker in marked.items() if isinstance(marker, dict)}


def _owner(ctx: RunContext[Any]) -> str:
    return str(ctx.deps.user.pk)


def _not_a_child(thread_id: str) -> ChildSessionRefusal:
    return ChildSessionRefusal("thread_id", f"{thread_id!r} is not a child of this conversation")


def _not_started(child: ChildSession) -> ChildSessionRefusal:
    thread_id = child.thread.thread_id
    if child.live:
        why = f"{thread_id!r} has not started yet, so it takes no message; wait, or cancel it"
    else:
        why = f"{thread_id!r} never ran, so it takes no message; start another"
    return ChildSessionRefusal("thread_id", why)


async def _exhausted(budgets: list[Any]) -> str | None:
    for limits in budgets:
        scope = limits.budgets[0].scope(None)
        if await limits.exhausted(scope=scope):
            return limits.id
    return None


__all__ = ["ChildSessionsToolset"]
