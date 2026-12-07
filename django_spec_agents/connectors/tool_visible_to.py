from __future__ import annotations

from typing import Literal

from pydantic_ai.tools import ToolDefinition


def tool_visible_to(tool_def: ToolDefinition, audience: Literal["model", "app"]) -> bool:
    """Whether `_meta.ui.visibility` lets `audience` see the tool, as pydantic-ai reads it."""
    match (tool_def.metadata or {}).get("meta"):
        case {"ui": {"visibility": list(visibility)}}:
            return audience in visibility
        case _:
            return True
