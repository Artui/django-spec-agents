from __future__ import annotations

import asyncio
import datetime
import json
import logging
from collections import defaultdict
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from pydantic_ai import RunContext
from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.tools import ToolDefinition
from pydantic_ai.toolsets import AbstractToolset, ToolsetTool
from pydantic_ai.usage import RunUsage

from django_spec_agents.policy.guard.tool_guard import ToolGuard
from django_spec_agents.widgets.compiler.types.evidence import Evidence
from django_spec_agents.widgets.compiler.utils import telling_leaves, telling_strings
from django_spec_agents.widgets.recipe.types.recipe_call import RecipeCall
from django_spec_agents.widgets.replay_tool_call import (
    _as_json,
    _holding,
    _named,
    _NoModel,
    _Rules,
)

logger = logging.getLogger(__name__)
_USER_TURNS = 3
_MOST_CALLS = 20
_RESULT_BYTES = 200_000
_TOOLSET_SECONDS = 10.0
_LONGEST_ANSWER = datetime.timedelta(hours=1)
_UTF_8 = ("utf-8", "surrogatepass")


async def gather_evidence(
    messages: Sequence[ModelMessage],
    render_call_id: str,
    data: Any,
    *,
    toolsets: Iterable[AbstractToolset[Any]],
    deps: Any,
    guard: ToolGuard | None,
    read_only_tools: Collection[str],
    client_tools: Collection[str],
) -> Evidence:
    """The calls before the render that its data may come from and a refresh may make again."""
    chat = _read(messages, render_call_id)
    shown = telling_leaves(data)
    made = [c for c in chat.made if c.turns_back == 0 or telling_leaves(c.result) & shown]
    names = {call.tool for call in made}
    places: dict[str, _Place] = {name: ("client", None) for name in names & set(client_tools)}
    rules = _Rules(consented=False, read_only_tools=frozenset(read_only_tools), guard=guard)
    ctx = RunContext(deps=deps, model=_NoModel(), usage=RunUsage(), run_step=1)
    offers = await _offers(list(toolsets), names - places.keys(), ctx)
    for name, (toolset_id, tool_def) in offers.items():
        if rules.allow(tool_def):
            places[name] = ("client" if tool_def.kind == "external" else "server", toolset_id)
    kept = list(reversed(_within_limits([call for call in made if call.tool in places])))
    calls = []
    for number, call in enumerate(kept, 1):
        side, toolset_id = places[call.tool]
        calls.append(
            RecipeCall(
                id=f"c{number}",
                tool=call.tool,
                toolset=toolset_id,
                side=side,
                arguments=call.arguments,
            )
        )
    return Evidence(
        ask=chat.ask,
        rendered_at=chat.rendered_at,
        calls=tuple(calls),
        results={recorded.id: call.result for recorded, call in zip(calls, kept, strict=True)},
        strings=frozenset().union(*(telling_strings(call.result) for call in chat.made)),
    )


_Place = tuple[Literal["server", "client"], str | None]


@dataclass(frozen=True)
class _Made:
    """A call that succeeded, as many user turns before the render as `turns_back`."""

    tool: str
    arguments: dict[str, Any]
    result: Any
    size: int
    turns_back: int


@dataclass(frozen=True)
class _Chat:
    """The transcript as a compile reads it, its calls nearest to the render first."""

    made: list[_Made]
    ask: str = ""
    rendered_at: datetime.datetime | None = None


def _read(messages: Sequence[ModelMessage], render_call_id: str) -> _Chat:
    """Walks back, results before calls. A prompt beside a result is a tool's, and no new turn."""
    index, render = _render(messages, render_call_id)
    if render is None:
        logger.warning("The transcript holds no render call %r", render_call_id)
        return _Chat([])
    made: dict[tuple[str, str], _Made] = {}
    returned: dict[str, ToolReturnPart] = {}
    asks: list[str] = []
    for message in reversed(messages[:index]):
        if isinstance(message, ModelRequest):
            returns = [part for part in message.parts if isinstance(part, ToolReturnPart)]
            returned |= {part.tool_call_id: part for part in returns}
            prompts = [part for part in message.parts if isinstance(part, UserPromptPart)]
            if prompts and not returns:
                asks.append("\n".join(map(_text, prompts)))
                if len(asks) == _USER_TURNS:
                    break
            continue
        for part in reversed(message.parts):
            if isinstance(part, ToolCallPart) and part.tool_name != render.tool_name:
                found = _made(part, returned.pop(part.tool_call_id, None), len(asks))
                if found is not None:
                    made.setdefault(
                        (found.tool, json.dumps(found.arguments, sort_keys=True)), found
                    )
    return _Chat(list(made.values()), asks[0] if asks else "", _rendered_at(messages, index))


def _render(messages: Sequence[ModelMessage], call_id: str) -> tuple[int, ToolCallPart | None]:
    for index in reversed(range(len(messages))):
        for part in messages[index].parts:
            if isinstance(part, ToolCallPart) and part.tool_call_id == call_id:
                return index, part
    return 0, None


def _rendered_at(messages: Sequence[ModelMessage], index: int) -> datetime.datetime | None:
    """The render's time, if its request has one: a response stored without is read as now."""
    before = messages[index - 1] if index else None
    asked = before.timestamp if isinstance(before, ModelRequest) else None
    answered = messages[index].timestamp
    if asked is None or answered is None or asked.tzinfo is None or answered.tzinfo is None:
        return None
    return answered if datetime.timedelta(0) <= answered - asked <= _LONGEST_ANSWER else None


def _text(prompt: UserPromptPart) -> str:
    content = [prompt.content] if isinstance(prompt.content, str) else prompt.content
    return "\n".join(item for item in content if isinstance(item, str))


def _made(call: ToolCallPart, returned: ToolReturnPart | None, turns_back: int) -> _Made | None:
    """The call with its result as a replay would give it, or `None` where either is no JSON."""
    if returned is None or returned.outcome != "success":
        return None
    try:
        arguments = call.args_as_dict(raise_if_invalid=True)
        json.dumps(arguments, allow_nan=False)
        result = _as_json(returned.content)
        size = len(json.dumps(result, ensure_ascii=False).encode(*_UTF_8))
    except (AssertionError, RecursionError, TypeError, ValueError):
        logger.warning("The call to %r is not JSON, so no recipe reads it", call.tool_name)
        return None
    return _Made(call.tool_name, arguments, result, size, turns_back)


def _within_limits(made: list[_Made]) -> list[_Made]:
    """The nearest calls that fit; one too large leaves its room to those before it."""
    kept, size = [], 0
    for call in made:
        if size + call.size <= _RESULT_BYTES:
            kept.append(call)
            size += call.size
    return kept[:_MOST_CALLS]


async def _offers(
    toolsets: list[AbstractToolset[Any]], names: set[str], ctx: RunContext[Any]
) -> dict[str, tuple[str | None, ToolDefinition]]:
    """Where a refresh would find each tool: under its own name, or one connector's new prefix."""
    leaves: list[AbstractToolset[Any]] = []
    for toolset in toolsets:
        toolset.apply(leaves.append)
    exact: dict[str, tuple[str | None, ToolDefinition]] = {}
    renamed: dict[str, list[tuple[str | None, ToolDefinition]]] = defaultdict(list)
    for toolset_id in dict.fromkeys(leaf.id for leaf in leaves):
        wanted = names - exact.keys()
        if not wanted:
            break
        tools = await _tools(toolsets, toolset_id, ctx)
        for name in wanted:
            tool = _named(tools, name)
            if name in tools:
                exact[name] = (toolset_id, tools[name].tool_def)
            elif tool is not None:
                renamed[name].append((toolset_id, tool.tool_def))
    return {name: found[0] for name, found in renamed.items() if len(found) == 1} | exact


async def _tools(
    toolsets: list[AbstractToolset[Any]], toolset_id: str | None, ctx: RunContext[Any]
) -> dict[str, ToolsetTool[Any]]:
    """What one leaf offers, opened as a replay opens it; none where it fails or shares its id."""
    tools: dict[str, ToolsetTool[Any]] = {}
    try:
        async with asyncio.timeout(_TOOLSET_SECONDS):
            found = _holding(toolsets, toolset_id)
            if found is not None:
                async with await found.for_run(ctx) as entered:
                    tools = await (await entered.for_run_step(ctx)).get_tools(ctx)
    except Exception:
        logger.warning("Toolset %r could not list its tools", toolset_id, exc_info=True)
    return tools


__all__ = ["gather_evidence"]
