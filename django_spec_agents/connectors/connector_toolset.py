from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass, field, replace
from typing import Any, Self

from pydantic_ai import ApprovalRequired, RunContext, ToolFailed, ToolReturn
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
_UNREACHABLE = (
    "its server could not be reached, or it is not signed in; the user, or an editor of a "
    "shared connector, connects it"
)
logger = logging.getLogger(__name__)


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
    _listing: dict[str, ToolsetTool[Any]] | None = field(default=None, init=False, repr=False)
    _unreachable: bool = field(default=False, init=False, repr=False)
    _entries: int = field(default=0, init=False, repr=False)

    @property
    def id(self) -> str | None:
        return self.wrapped.id

    def tool_name(self, server_name: str) -> str:
        """The name the model is offered for the server's `server_name`."""
        return f"{self.prefix}{_SEPARATOR}{server_name}"

    async def for_run(self, ctx: RunContext[Any]) -> ConnectorToolset:
        try:
            return replace(self, wrapped=await self.wrapped.for_run(ctx))
        except Exception:
            unreachable = replace(self)
            unreachable._left(during="resolving its credential")
            return unreachable

    async def __aenter__(self) -> Self:
        if self._unreachable:
            return self
        try:
            await self.wrapped.__aenter__()
        except Exception:
            self._left(during="connecting")
        else:
            self._entries += 1
        return self

    async def __aexit__(self, *args: Any) -> bool | None:
        if not self._entries:
            return None
        self._entries -= 1
        return await self.wrapped.__aexit__(*args)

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
            f"  - `{self.tool_name(name)}`: {self._reason(name, listed)}" for name in missing
        )
        return "\n".join(lines)

    async def call_tool(
        self, name: str, tool_args: dict[str, Any], ctx: RunContext[Any], tool: ToolsetTool[Any]
    ) -> Any:
        server_name = name.removeprefix(self.prefix + _SEPARATOR)
        mark = answered_by_mark(ctx)
        if mark is not None:
            raise ToolFailed(f"Only the user can approve {name}, not {mark}.")
        if not ctx.tool_call_approved and server_name not in self.always_allowed:
            raise ApprovalRequired
        try:
            async with asyncio.timeout(self.limits.call_timeout):
                result = await self.wrapped.call_tool(server_name, tool_args, ctx, tool)
        except TimeoutError:
            raise ToolFailed(
                f"{name} did not answer within this connector's {self.limits.call_timeout:g} "
                "second deadline. Narrow the request and call again, or tell the user the "
                "server is slow."
            ) from None
        size = len(to_json(_for_model(result), fallback=str, bytes_mode="base64"))
        if size > self.limits.max_result_bytes:
            raise ToolFailed(
                f"{name} produced a {size} byte result, over this connector's "
                f"{self.limits.max_result_bytes} byte ceiling. Narrow the request (add or "
                "tighten a filter, lower a limit, or select fewer fields) and call again. The "
                "result was not truncated: a partial payload would look complete."
            )
        return result

    async def _listed(self, ctx: RunContext[Any]) -> dict[str, ToolsetTool[Any]]:
        """The server's tools, listed once per run; a failed listing is none, and says so."""
        if self._listing is None and not self._unreachable:
            try:
                self._listing = await self.wrapped.get_tools(ctx)
            except Exception:
                self._left(during="listing its tools")
        return self._listing or {}

    def _left(self, *, during: str) -> None:
        self._unreachable = True
        logger.warning(
            "Connector %s (%s) left the run: %s failed.",
            self.connector_id,
            self.host,
            during,
            exc_info=True,
        )

    def _reason(self, name: str, listed: dict[str, ToolsetTool[Any]]) -> str:
        if self._unreachable:
            return _UNREACHABLE
        return _CHANGED if name in listed else _GONE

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


def _for_model(result: Any) -> Any:
    """What the model is sent: a `ToolReturn`'s metadata, such as an MCP App record, is not."""
    if isinstance(result, ToolReturn):
        return (
            result.return_value if result.content is None else [result.return_value, result.content]
        )
    return result


__all__ = ["ConnectorToolset"]
