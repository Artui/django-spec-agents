from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass, replace
from typing import Any

from pydantic_ai import ApprovalRequired, RunContext, ToolFailed
from pydantic_ai.tools import ToolDefinition
from pydantic_ai.toolsets import ToolsetTool, WrapperToolset
from pydantic_core import to_json

from django_spec_agents.connectors.snapshot_tool import snapshot_tool
from django_spec_agents.connectors.types.approved_tool import ApprovedTool
from django_spec_agents.connectors.types.connector_limits import ConnectorLimits
from django_spec_agents.policy.approvals.utils import answered_by_mark
from django_spec_agents.types.connector_metadata_key import CONNECTOR_METADATA_KEY
from django_spec_agents.types.unavailable_instruction import UNAVAILABLE_INSTRUCTION

_TOOL_NAME = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")
_SEPARATOR = "__"
_CHANGED = "it changed on its server since the user approved it; the user re-approves it"
_GONE = "its server no longer offers it as the user approved it; the user re-approves it"


@dataclass
class ConnectorToolset(WrapperToolset[Any]):
    """One connector's `MCPToolset`, offering only what the user approved, and asking every time.

    `connector_toolsets` builds it; see the Connectors page for what each field holds.
    """

    connector_id: str
    prefix: str
    host: str
    allowed: frozenset[str]
    approved: frozenset[ApprovedTool]
    always_allowed: frozenset[str]
    claimed: frozenset[str]
    limits: ConnectorLimits

    @property
    def id(self) -> str | None:
        return self.wrapped.id

    def tool_name(self, server_name: str) -> str:
        """The name the model is offered for the server's `server_name`."""
        return f"{self.prefix}{_SEPARATOR}{server_name}"

    async def get_tools(self, ctx: RunContext[Any]) -> dict[str, ToolsetTool[Any]]:
        tools: dict[str, ToolsetTool[Any]] = {}
        for name, tool in (await self._listed(ctx)).items():
            if self._offers(tool.tool_def):
                offered = self.tool_name(name)
                tools[offered] = replace(tool, toolset=self, tool_def=self._offered(tool.tool_def))
        return tools

    async def get_instructions(self, ctx: RunContext[Any]) -> str | None:
        listed = await self._listed(ctx)
        current = {snapshot_tool(tool.tool_def) for tool in listed.values()}
        missing = sorted({entry.name for entry in self.approved if self._lists(entry, current)})
        if not missing:
            return None
        lines = [UNAVAILABLE_INSTRUCTION]
        lines.extend(
            f"  - `{self.tool_name(name)}`: {_CHANGED if name in listed else _GONE}"
            for name in missing
        )
        return "\n".join(lines)

    async def call_tool(
        self, name: str, tool_args: dict[str, Any], ctx: RunContext[Any], tool: ToolsetTool[Any]
    ) -> Any:
        server_name = name.removeprefix(self.prefix + _SEPARATOR)
        if str(answered_by_mark(ctx) or "").startswith("routine:"):
            raise ToolFailed(f"A routine cannot approve {name}; the user has to.")
        if not ctx.tool_call_approved and server_name not in self.always_allowed:
            raise ApprovalRequired
        ctx = replace(ctx, tool_name=server_name)
        tool = replace(tool, tool_def=replace(tool.tool_def, name=server_name))
        try:
            async with asyncio.timeout(self.limits.call_timeout):
                result = await self.wrapped.call_tool(server_name, tool_args, ctx, tool)
        except TimeoutError:
            raise ToolFailed(
                f"{name} did not answer within this connector's {self.limits.call_timeout:g} "
                "second deadline. Narrow the request and call again, or tell the user the "
                "server is slow."
            ) from None
        size = len(to_json(result, fallback=str, bytes_mode="base64"))
        if size > self.limits.max_result_bytes:
            raise ToolFailed(
                f"{name} produced a {size} byte result, over this connector's "
                f"{self.limits.max_result_bytes} byte ceiling. Narrow the request (add or "
                "tighten a filter, lower a limit, or select fewer fields) and call again. The "
                "result was not truncated: a partial payload would look complete."
            )
        return result

    async def _listed(self, ctx: RunContext[Any]) -> dict[str, ToolsetTool[Any]]:
        return await self.wrapped.get_tools(ctx)

    def _fits(self, server_name: str) -> bool:
        """Allowed, model-sized and unclaimed; each conjunct has its own test in this module's."""
        offered = self.tool_name(server_name)
        return (
            server_name in self.allowed
            and bool(_TOOL_NAME.match(offered))
            and (offered not in self.claimed)
        )

    def _offers(self, tool_def: ToolDefinition) -> bool:
        return self._fits(tool_def.name) and snapshot_tool(tool_def) in self.approved

    def _lists(self, entry: ApprovedTool, current: set[ApprovedTool]) -> bool:
        return self._fits(entry.name) and entry not in current

    def _offered(self, tool_def: ToolDefinition) -> ToolDefinition:
        asks = tool_def.kind == "function" and tool_def.name not in self.always_allowed
        marker = {"id": self.connector_id, "prefix": self.prefix, "host": self.host}
        return replace(
            tool_def,
            name=self.tool_name(tool_def.name),
            kind="unapproved" if asks else tool_def.kind,
            metadata={**(tool_def.metadata or {}), CONNECTOR_METADATA_KEY: marker},
        )


__all__ = ["ConnectorToolset"]
