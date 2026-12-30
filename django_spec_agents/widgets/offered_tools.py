from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterable, Set
from typing import Any

from pydantic_ai.capabilities import AgentCapability
from pydantic_ai.toolsets import AbstractToolset

from django_spec_agents.widgets.replay_tool_call import Definitions, _holding
from django_spec_agents.widgets.unrun_context import unrun_context
from django_spec_agents.widgets.unrun_hooks import UnrunHooks
from django_spec_agents.widgets.unrun_toolset import UnrunToolset
from django_spec_agents.widgets.utils import is_in_a_connector, warn_of_failure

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
    leaves: list[AbstractToolset[Any]] = []
    for toolset in toolsets:
        toolset.apply(leaves.append)
    ids = list(dict.fromkeys(leaf.id for leaf in leaves))
    async with asyncio.TaskGroup() as group:
        listing = [
            group.create_task(_listed(toolsets, capabilities, toolset_id, names, deps))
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
    deps: Any,
) -> dict[str, Definitions | None]:
    """One leaf's tools as a replay finds them, `None` where hidden; nothing where it fails."""
    listed: dict[str, Definitions | None] = {}
    from_connector = is_in_a_connector(toolsets, toolset_id)
    try:
        async with asyncio.timeout(_TOOLSET_SECONDS):
            found = _holding(toolsets, toolset_id)
            if found is not None:
                ctx = unrun_context(toolsets, deps, capabilities)
                hooks = await UnrunHooks.of(capabilities, ctx)
                async with UnrunToolset(
                    found, hooks, ctx, from_connector=from_connector
                ) as toolset:
                    own = await toolset.listed()
                    listed = {name: toolset.definitions(name) for name in names & own.keys()}
    except Exception as error:
        warn_of_failure(
            logger,
            error,
            "Toolset %r could not list its tools",
            toolset_id,
            from_connector=from_connector,
        )
    return listed


__all__ = ["offered_tools"]
