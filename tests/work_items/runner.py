from __future__ import annotations

from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from datetime import timedelta
from itertools import count
from typing import Any

from asgiref.sync import sync_to_async
from django.http import HttpRequest
from pydantic_ai import Agent, DeferredToolRequests, DeferredToolResults
from pydantic_ai.models.function import FunctionModel
from pydantic_ai.toolsets import FunctionToolset

from django_spec_agents.agent.types.agent_deps import AgentDeps
from django_spec_agents.child_sessions.act_as_stored_chain import act_as_stored_chain
from django_spec_agents.child_sessions.child_lineage_for import child_lineage_for
from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.contrib.store.default_inbound_queue import DefaultInboundQueue
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.headless.types.headless_start import HeadlessStart
from django_spec_agents.headless.types.run_stop import RunStop
from django_spec_agents.persistence.types.child_lineage_record import ChildLineageRecord
from django_spec_agents.persistence.types.conversation import Conversation
from django_spec_agents.persistence.types.run_outcome import RunOutcome
from django_spec_agents.persistence.types.run_waiting import RunWaiting
from django_spec_agents.persistence.types.thread_ref import ThreadRef
from tests.named_agents.testapp.models import Bot, TeamAgent, TeamWork


def request_of(user: Any) -> HttpRequest:
    request = HttpRequest()
    request.user = user
    return request


@dataclass
class StoreRunner:
    """A HeadlessRunner over the reference stores: it saves the lineage, then composes from it.
    ``seen`` is every run's deps; without ``acts`` it forgets to act as the stored chain, and
    without ``composes`` it rebuilds nothing from the lineage."""

    mounts: dict[str, tuple[FunctionModel, Sequence[Any]]] = field(default_factory=dict)
    principals: Any = field(default_factory=TeamWork.principal_resolvers)
    acts: bool = True
    composes: bool = True
    mounted: Sequence[Any] = ()
    instructions: Any = None
    mentioned: tuple[str, ...] = ()
    on_claim: Callable[[], Any] = lambda: None
    holds: bool = True
    quiet: bool = False
    limit: float | None = None
    numbers: Iterator[int] = field(default_factory=lambda: count(1))
    seen: list[AgentDeps] = field(default_factory=list)
    cancelled: list[str] = field(default_factory=list)
    started: list[dict[str, Any]] = field(default_factory=list)
    histories: dict[str, list[Any]] = field(default_factory=dict)

    def store(self, agent_id: str) -> DefaultConversationStore:
        return DefaultConversationStore(scope=agent_id, agent_model=TeamAgent)

    async def start(
        self, agent_id: str, prompt: str, principal: Any, **kwargs: Any
    ) -> HeadlessStart:
        self.started.append({"agent_id": agent_id, "principal": principal, **kwargs})
        return HeadlessStart("c-direct", "r-direct")

    async def cancel(self, thread_id: str, principal: Any) -> bool:
        self.cancelled.append(thread_id)
        return self.holds

    async def run_to_first_stop(
        self,
        agent_id: str,
        prompt: str,
        principal: Any,
        *,
        timeout: float,
        thread_id: str | None = None,
        parent: ThreadRef | None = None,
        lineage: ChildLineageRecord | None = None,
        capabilities: Sequence[Any] = (),
        parent_run_id: str | None = None,
        routine_id: str | None = None,
    ) -> RunStop:
        assert thread_id is not None
        messages = [{"id": "u1", "role": "user", "content": prompt}]
        await self.store(agent_id).save(
            Conversation(thread_id, messages, parent=parent, lineage=lineage),
            request=request_of(principal),
        )
        return await self.run(agent_id, thread_id, principal, capabilities)

    async def approve(self, agent_id: str, thread_id: str, user: Any) -> RunStop:
        """The run that resumes a parked thread once ``user`` approved its last call."""
        history = self.histories[thread_id]
        approvals = {part.tool_call_id: True for part in history[-1].tool_calls}
        return await self.run(
            agent_id,
            thread_id,
            user,
            prompt=None,
            message_history=history,
            deferred_tool_results=DeferredToolResults(approvals=approvals),
        )

    async def run(
        self,
        agent_id: str,
        thread_id: str,
        user: Any,
        capabilities: Sequence[Any] = (),
        *,
        prompt: str | None = "go",
        **resumed: Any,
    ) -> RunStop:
        """One run of a stored thread as ``user``, as a transport opens and runs it."""
        request, runs = request_of(user), DefaultRunStore()
        stored = await self.store(agent_id).load(thread_id, request=request)
        assert stored is not None
        model, toolsets = self.mounts[agent_id]
        rebuilt = child_lineage_for(
            stored,
            agent_id=agent_id,
            owner=str(user.pk),
            queue=DefaultInboundQueue(),
        )
        deps = AgentDeps(
            user=user, call_context={"request": request}, mentioned_agents=self.mentioned
        )
        run_id = f"r{next(self.numbers)}-{thread_id}"
        await runs.claim(thread_id, run_id, request=request, lease=timedelta(minutes=1))
        await sync_to_async(self.on_claim)()
        outcome, waiting = RunOutcome.ERROR, ()
        try:
            if self.acts:
                deps = await act_as_stored_chain(
                    deps,
                    stored,
                    agent_id=agent_id,
                    queue=DefaultInboundQueue(),
                    principals=self.principals,
                )
            agent = Agent(
                model,
                toolsets=[*toolsets, FunctionToolset([own_tool])],
                output_type=[str, DeferredToolRequests],
                instructions=self.instructions,
                capabilities=self.mounted,
            )
            result = await agent.run(
                prompt,
                deps=deps,
                conversation_id=thread_id,
                timeout=self.limit,
                capabilities=[*capabilities, *(rebuilt if self.composes else [])],
                **resumed,
            )
            self.histories[thread_id] = result.all_messages()
            outcome = RunOutcome.COMPLETED
            if isinstance(result.output, DeferredToolRequests):
                [call] = [*result.output.approvals, *result.output.calls]
                outcome = RunOutcome.WAITING
                waiting = (RunWaiting("approval", call.tool_name, call.tool_call_id, True),)
        except Exception:
            if not self.quiet:
                raise
        finally:
            self.seen.append(deps)
            await runs.finish(thread_id, run_id, outcome, request=request, waiting=waiting)
        return RunStop(thread_id, run_id, outcome, waiting)


def own_tool() -> str:
    """A tool only this mount has."""
    return "mine"


async def in_chat(
    toolset: Any, model: Any, deps: AgentDeps, *, capabilities: Sequence[Any] = ()
) -> list[Any]:
    """What each tool call of a run in the thread ``chat`` returned."""
    agent = Agent(model, toolsets=[toolset])
    result = await agent.run("go", deps=deps, conversation_id="chat", capabilities=capabilities)
    return [
        part.content
        for message in result.all_messages()
        for part in message.parts
        if part.part_kind == "tool-return"
    ]


def named(handle: str, sponsor: Any, *, agent_id: str | None = None, **bot: Any) -> TeamAgent:
    """A named agent with an identity of its own."""
    Bot.objects.create(key=f"{handle}-bot", **bot)
    return TeamAgent.objects.create(
        handle=handle, agent_id=agent_id or handle, identity_key=f"{handle}-bot", sponsor=sponsor
    )
