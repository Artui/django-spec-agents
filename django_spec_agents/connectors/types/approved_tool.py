from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class ApprovedTool:
    """A server tool as the user approved it: its name, `tool_schema_hash` and view.

    `view_uri` is the `ui://` view approved with it, `None` before views; it never decides a match.
    """

    name: str
    schema_hash: str
    view_uri: str | None = field(default=None, compare=False)
