from __future__ import annotations

import asyncio
from collections.abc import Sequence
from typing import Any

import pytest
from pydantic_ai import Agent, RunContext
from pydantic_ai.messages import ModelMessage
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel


def enqueued_activities(*deliveries: Sequence[Any]) -> list[dict[str, Any]]:
    """The stored form of what the AG-UI adapter emits for each ``ctx.enqueue(*delivery)``."""
    pytest.importorskip("ag_ui.core")
    return asyncio.run(_emit(deliveries))


def replayed(messages: list[Any]) -> list[ModelMessage]:
    """What pydantic-ai's AG-UI adapter loads back from stored ``messages``."""
    pytest.importorskip("ag_ui.core")
    from ag_ui.core import Message
    from pydantic import TypeAdapter
    from pydantic_ai.ui.ag_ui import AGUIAdapter

    return AGUIAdapter.load_messages(TypeAdapter(list[Message]).validate_python(messages))


async def _emit(deliveries: Sequence[Sequence[Any]]) -> list[dict[str, Any]]:
    from ag_ui.core import ActivityMessage, EventType, RunAgentInput, UserMessage
    from pydantic_ai.ui.ag_ui import AGUIAdapter

    calls = 0

    async def stream(_: list[ModelMessage], __: AgentInfo) -> Any:
        nonlocal calls
        calls += 1
        if calls == 1:
            yield {0: DeltaToolCall(name="send", json_args="{}", tool_call_id="c1")}
        else:
            yield "done"

    agent = Agent(FunctionModel(stream_function=stream))

    @agent.tool
    def send(ctx: RunContext[None]) -> str:
        for delivery in deliveries:
            ctx.enqueue(*delivery)
        return "sent"

    run_input = RunAgentInput(
        thread_id="t1",
        run_id="r1",
        state={},
        messages=[UserMessage(id="u1", role="user", content="send it")],
        tools=[],
        context=[],
        forwarded_props={},
    )
    activities: list[dict[str, Any]] = []
    async for event in AGUIAdapter(agent=agent, run_input=run_input).run_stream():
        if event.type == EventType.ACTIVITY_SNAPSHOT:
            activity = ActivityMessage(
                id=event.message_id, activity_type=event.activity_type, content=event.content
            )
            activities.append(activity.model_dump(mode="json", by_alias=True, exclude_none=True))
    return activities
