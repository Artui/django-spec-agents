from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class ApprovedTool:
    """A server tool as the user approved it: its name, `tool_schema_hash`, view and audience.

    `view_uri` is its `ui://` view (`None` before views, never matched); `app_only`, a view's tool.
    `read_only` is whether the server said then that it only reads, never matched; `None` is an
    approval older than this field, or one stored by code that did not record it.
    """

    name: str
    schema_hash: str
    view_uri: str | None = field(default=None, compare=False)
    app_only: bool = False
    read_only: bool | None = field(default=None, compare=False)
