from __future__ import annotations

from typing import Any

from pydantic_ai.tools import ToolDefinition

from django_spec_agents.types.connector_metadata_key import CONNECTOR_METADATA_KEY


def connector_marker(tool_def: ToolDefinition) -> dict[str, Any] | None:
    """`ConnectorToolset`'s marker, a dict; any other value there is some tool's own."""
    marker = (tool_def.metadata or {}).get(CONNECTOR_METADATA_KEY)
    return marker if isinstance(marker, dict) else None


__all__ = ["connector_marker"]
