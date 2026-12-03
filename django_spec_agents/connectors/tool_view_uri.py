from __future__ import annotations

from pydantic_ai.tools import ToolDefinition


def tool_view_uri(tool_def: ToolDefinition) -> str | None:
    """The tool's `_meta.ui.resourceUri`, read as pydantic-ai reads it to attach an app record."""
    match (tool_def.metadata or {}).get("meta"):
        case {"ui": {"resourceUri": str(uri)}} | {"ui/resourceUri": str(uri)}:
            return uri
        case _:
            return None
