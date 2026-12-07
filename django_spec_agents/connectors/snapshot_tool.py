from __future__ import annotations

from pydantic_ai.tools import ToolDefinition

from django_spec_agents.connectors.tool_schema_hash import tool_schema_hash
from django_spec_agents.connectors.tool_view_uri import tool_view_uri
from django_spec_agents.connectors.tool_visible_to import tool_visible_to
from django_spec_agents.connectors.types.approved_tool import ApprovedTool


def snapshot_tool(tool_def: ToolDefinition) -> ApprovedTool:
    """A server tool, as an `MCPToolset` lists it, as the snapshot entry a run compares against.

    `app_only` marks a tool visible to apps and not the model; one visible to no one is not.
    """
    return ApprovedTool(
        name=tool_def.name,
        schema_hash=tool_schema_hash(tool_def.description, tool_def.parameters_json_schema),
        view_uri=tool_view_uri(tool_def),
        app_only=not tool_visible_to(tool_def, "model") and tool_visible_to(tool_def, "app"),
    )
