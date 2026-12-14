from __future__ import annotations

import asyncio
import logging
from collections.abc import Set
from typing import Any

from pydantic_ai import RunContext
from pydantic_ai.tools import ToolDefinition
from pydantic_ai.toolsets import AbstractToolset, ToolsetTool

from django_spec_agents.widgets.replay_tool_call import _holding

logger = logging.getLogger(__name__)
_TOOLSET_SECONDS = 10.0


async def offered_tools(
    toolsets: list[AbstractToolset[Any]], names: Set[str], ctx: RunContext[Any]
) -> dict[str, tuple[str | None, ToolDefinition]]:
    """Each tool's place: its own name, in the first toolset that offers it. All list at once."""
    if not names:
        return {}
    leaves: list[AbstractToolset[Any]] = []
    for toolset in toolsets:
        toolset.apply(leaves.append)
    ids = list(dict.fromkeys(leaf.id for leaf in leaves))
    async with asyncio.TaskGroup() as group:
        listing = [group.create_task(_tools(toolsets, toolset_id, ctx)) for toolset_id in ids]
    found: dict[str, tuple[str | None, ToolDefinition]] = {}
    for toolset_id, task in zip(ids, listing, strict=True):
        tools = task.result()
        found |= {
            name: (toolset_id, tools[name].tool_def) for name in names & tools.keys() - found.keys()
        }
    return found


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


__all__ = ["offered_tools"]
