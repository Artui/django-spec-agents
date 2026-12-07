from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class ApprovedTool:
    """A server tool as the user approved it: its name, `tool_schema_hash`, view and audience.

    `view_uri` is its `ui://` view (`None` before views, never matched); `app_only`, a view's tool.
    """

    name: str
    schema_hash: str
    view_uri: str | None = field(default=None, compare=False)
    app_only: bool = False
