from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterable, Set
from typing import Any

from pydantic_ai import RunContext
from pydantic_ai.capabilities import AgentCapability
from pydantic_ai.toolsets import AbstractToolset

from django_spec_agents.widgets.replay_tool_call import Definitions, _holding
from django_spec_agents.widgets.unrun_context import unrun_context
from django_spec_agents.widgets.unrun_hooks import UnrunHooks

logger = logging.getLogger(__name__)
_TOOLSET_SECONDS = 10.0


async def offered_tools(
    toolsets: list[AbstractToolset[Any]],
    capabilities: Iterable[AgentCapability[Any]],
    names: Set[str],
    deps: Any,
) -> dict[str, tuple[str | None, Definitions]]:
    """Each tool's place: its own name, in the first toolset that declares it, unless hidden."""
    if not names:
        return {}
    capabilities = list(capabilities)
    ctx = unrun_context(toolsets, deps, capabilities)
    leaves: list[AbstractToolset[Any]] = []
    for toolset in toolsets:
        toolset.apply(leaves.append)
    ids = list(dict.fromkeys(leaf.id for leaf in leaves))
    async with asyncio.TaskGroup() as group:
        listing = [
            group.create_task(_listed(toolsets, capabilities, toolset_id, names, ctx))
            for toolset_id in ids
        ]
    found: dict[str, tuple[str | None, Definitions | None]] = {}
    for toolset_id, task in zip(ids, listing, strict=True):
        for name, definitions in task.result().items():
            found.setdefault(name, (toolset_id, definitions))
    return {name: (place, both) for name, (place, both) in found.items() if both is not None}


async def _listed(
    toolsets: list[AbstractToolset[Any]],
    capabilities: list[AgentCapability[Any]],
    toolset_id: str | None,
    names: Set[str],
    ctx: RunContext[Any],
) -> dict[str, Definitions | None]:
    """One leaf's tools as a replay finds them, `None` where hidden; nothing where it fails."""
    listed: dict[str, Definitions | None] = {}
    try:
        async with asyncio.timeout(_TOOLSET_SECONDS):
            found = _holding(toolsets, toolset_id)
            if found is not None:
                hooks = await UnrunHooks.of(capabilities, ctx)
                async with await found.for_run(ctx) as entered:
                    tools = await (await entered.for_run_step(ctx)).get_tools(ctx)
                    prepared = await hooks.prepared(tools, ctx)
                    listed = {
                        name: (tools[name].tool_def, prepared[name]) if name in prepared else None
                        for name in names & tools.keys()
                    }
    except Exception:
        logger.warning("Toolset %r could not list its tools", toolset_id, exc_info=True)
    return listed


__all__ = ["offered_tools"]
