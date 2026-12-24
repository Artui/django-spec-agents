from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

from django_spec_agents import ScopedConversationStore, WakingInboundQueue
from django_spec_agents.child_sessions.child_sessions_toolset import ChildSessionsToolset
from django_spec_agents.child_sessions.drain_inbound import DrainInbound
from django_spec_agents.child_sessions.types.child_session_limits import ChildSessionLimits
from django_spec_agents.contrib.store.default_child_session_index import DefaultChildSessionIndex
from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.contrib.store.default_inbound_queue import DefaultInboundQueue
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.headless.types.headless_start import HeadlessStart

CHILD_TIMEOUT = 300.0

run_store = DefaultRunStore()
inbox = DefaultInboundQueue()
index = DefaultChildSessionIndex(run_store)


class Server:
    def __init__(self, agent_id: str, toolsets: Sequence[Any]) -> None:
        self.agent_id, self.toolsets = agent_id, list(toolsets)


class ServerRunner:
    accepts_prompt_metadata = True

    def __init__(self, server: Server, *, index: DefaultChildSessionIndex) -> None:
        self.server, self.index = server, index
        self.starts: list[dict[str, Any]] = []

    async def start(
        self, agent_id: str, prompt: str, principal: Any, **kwargs: Any
    ) -> HeadlessStart:
        self.starts.append({"agent_id": agent_id, "prompt": prompt, **kwargs})
        return HeadlessStart(thread_id=kwargs["thread_id"], run_id=f"run-{len(self.starts)}")


class LateRunner:
    def __init__(self, build: Callable[[], Any]) -> None:
        self._build, self._built = build, None

    def __getattr__(self, name: str) -> Any:
        if self._built is None:
            self._built = self._build()
        return getattr(self._built, name)


runner = LateRunner(lambda: ServerRunner(server, index=index))

inbound_queue = WakingInboundQueue(
    inbox,
    runner,
    run_store,
    CHILD_TIMEOUT,
    conversations={
        "support": ScopedConversationStore(DefaultConversationStore(), scope="support"),
        "research": ScopedConversationStore(DefaultConversationStore(), scope="research"),
    },
)

children = ChildSessionsToolset(
    "support",
    agents={"research": "Reads the docs and answers one question."},
    runner=runner,
    index=index,
    queue=inbound_queue,
    limits=ChildSessionLimits(timeout=CHILD_TIMEOUT),
)

server = Server("support", toolsets=[children])

drain = DrainInbound(inbox, "support")
