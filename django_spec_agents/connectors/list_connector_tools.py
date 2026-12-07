from __future__ import annotations

from typing import Any

from pydantic_ai.tools import ToolDefinition

from django_spec_agents.connectors.tool_visible_to import tool_visible_to


async def list_connector_tools(
    toolset: Any,
) -> tuple[tuple[ToolDefinition, ...], tuple[ToolDefinition, ...]]:
    """An `MCPToolset`'s model tools and app-only tools, apart, each as `snapshot_tool` reads it."""
    model: list[ToolDefinition] = []
    app_only: list[ToolDefinition] = []
    for tool in await toolset.list_tools():
        tool_def = ToolDefinition(
            name=tool.name,
            description=tool.description,
            parameters_json_schema=tool.model_dump(by_alias=True)["inputSchema"],
            metadata={
                "meta": tool.meta,
                "annotations": (
                    tool.annotations.model_dump(by_alias=True) if tool.annotations else None
                ),
            },
        )
        if tool_visible_to(tool_def, "model"):
            model.append(tool_def)
        elif tool_visible_to(tool_def, "app"):
            app_only.append(tool_def)
    return tuple(model), tuple(app_only)
