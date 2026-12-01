from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ApprovedTool:
    """A server tool as the user approved it: its name and `tool_schema_hash` of its definition."""

    name: str
    schema_hash: str
