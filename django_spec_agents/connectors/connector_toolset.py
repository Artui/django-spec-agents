from __future__ import annotations

import asyncio
import base64
import binascii
import logging
import re
import time
from dataclasses import dataclass, field, replace
from typing import Any, Literal, Self

from pydantic_ai import ApprovalRequired, ModelRetry, RunContext, ToolFailed, ToolReturn
from pydantic_ai.tools import ToolDefinition
from pydantic_ai.toolsets import ToolsetTool, WrapperToolset
from pydantic_core import to_json

from django_spec_agents.connectors.connector_limit_error import ConnectorLimitError
from django_spec_agents.connectors.connector_view_refused_error import ConnectorViewRefusedError
from django_spec_agents.connectors.describe_failure import describe_failure
from django_spec_agents.connectors.list_connector_tools import list_connector_tools
from django_spec_agents.connectors.snapshot_tool import snapshot_tool
from django_spec_agents.connectors.tool_visible_to import tool_visible_to
from django_spec_agents.connectors.types.approved_tool import ApprovedTool
from django_spec_agents.connectors.types.connector_call_answer import ConnectorCallAnswer
from django_spec_agents.connectors.types.connector_limits import ConnectorLimits
from django_spec_agents.policy.approvals.utils import answered_by_mark
from django_spec_agents.policy.audit.types.audit_event import AuditEvent
from django_spec_agents.policy.audit.types.audit_logger import AuditLogger
from django_spec_agents.policy.audit.types.call_clearance import CallClearance
from django_spec_agents.policy.audit.utils import arguments_repr, user_id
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
_UNCHECKED = "whether the user may still use it could not be checked"
_MCP_APP = "mcp_app"
_VIEW_MIME_TYPE = "text/html;profile=mcp-app"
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
    _left_as: Literal["not_connected", "unreachable"] | None = field(
        default=None, init=False, repr=False
    )
    _keyless: str = field(default="", init=False, repr=False)
    _entries: int = field(default=0, init=False, repr=False)

    @property
    def id(self) -> str | None:
        return self.wrapped.id

    @property
    def left(self) -> Literal["not_connected", "unreachable"] | None:
        """Why this run's copy left the run, or `None`; final once `get_tools` has returned."""
        return self._left_as

    def tool_name(self, server_name: str) -> str:
        """The name the model is offered for the server's `server_name`."""
        return f"{self.prefix}{_SEPARATOR}{server_name}"

    async def for_run(self, ctx: RunContext[Any]) -> ConnectorToolset:
        try:
            return replace(self, wrapped=await self.wrapped.for_run(ctx))
        except Exception as error:
            unreachable = replace(self)
            unreachable._left(error, during="resolving its credential")
            return unreachable

    async def __aenter__(self) -> Self:
        if self._left_as is not None:
            return self
        try:
            await self.wrapped.__aenter__()
        except Exception as error:
            self._left(error, during="connecting")
        else:
            self._entries += 1
        return self

    async def __aexit__(self, *args: Any) -> bool | None:
        if not self._entries:
            return None
        self._entries -= 1
        try:
            return await self.wrapped.__aexit__(*args)
        except Exception as error:
            # A dead server's session raises here. An error in the body goes on as it was.
            self._unclosed(error)
            return None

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
        stands = await self._still_admitted(server_name, ctx)
        if not ctx.tool_call_approved:
            listed = (await self._listed(ctx)).get(server_name)
            live = listed.tool_def if listed else None
            if not stands or not self._runs_unasked(server_name, live):
                raise ApprovalRequired
        try:
            async with asyncio.timeout(self.limits.call_timeout):
                result = await self.wrapped.call_tool(server_name, tool_args, ctx, tool)
        except TimeoutError:
            raise ConnectorLimitError(
                f"{name} did not answer within this connector's {self.limits.call_timeout:g} "
                "second deadline. Narrow the request and call again, or tell the user the "
                "server is slow.",
                "call_timeout",
            ) from None
        except (ToolFailed, ModelRetry) as refusal:
            # A refusal is raised, so the measure of a result below never sees it.
            size = len(to_json(refusal.message))
            if size <= self.limits.max_result_bytes:
                raise
            withheld = (
                f"The server refused the call to {name}. Its message was {size} bytes, over this "
                f"connector's {self.limits.max_result_bytes} byte ceiling, so it is left out. "
                "Check the arguments before calling again, or tell the user."
            )
            if isinstance(refusal, ModelRetry):
                raise ModelRetry(withheld) from None
            raise ConnectorLimitError(withheld, "max_result_bytes") from None
        if isinstance(result, ToolReturn) and not self._shows_view(server_name, result.metadata):
            result = _without_view(result)
        size = len(to_json(_for_model(result), fallback=str, bytes_mode="base64"))
        if size > self.limits.max_result_bytes:
            raise ConnectorLimitError(
                f"{name} produced a {size} byte result, over this connector's "
                f"{self.limits.max_result_bytes} byte ceiling. Narrow the request (add or "
                "tighten a filter, lower a limit, or select fewer fields) and call again. The "
                "result was not truncated: a partial payload would look complete.",
                "max_result_bytes",
            )
        return result

    async def read_view(self, uri: str) -> dict[str, Any]:
        """The MCP `ReadResourceResult` of an approved tool's `ui://` view, within the view bounds.

        Refused with `ConnectorViewRefusedError`, never truncated: a `uri` that is not the
        `view_uri` of a tool this connector allows and the user approved, a result that is not
        one `text/html;profile=mcp-app` item, HTML over `max_view_bytes`, or a server slower
        than `view_timeout`. `_meta.ui` falls back to the resource's listing entry. Reads need
        a static credential, as `connector_view_toolset` builds.
        """
        if not uri.startswith("ui://"):
            raise ConnectorViewRefusedError(f"{uri!r} is not a ui:// view.")
        if not any(e.view_uri == uri and e.name in self.allowed for e in self.approved):
            raise ConnectorViewRefusedError(
                f"{uri!r} is not the view of a tool this connector allows and the user approved."
            )
        leaf: Any = self.wrapped
        try:
            async with asyncio.timeout(self.limits.view_timeout):
                result = await leaf.read_resource_for_app(uri)
                item = self._view_item(uri, result.get("contents") or [])
                item = await _with_listed_ui(leaf, uri, item)
        except TimeoutError:
            raise ConnectorViewRefusedError(
                f"{uri!r} did not answer within this connector's {self.limits.view_timeout:g} "
                "second view deadline."
            ) from None
        return {**result, "contents": [item]}

    async def call_tool_for_view(
        self,
        name: str,
        arguments: Any,
        *,
        audit_logger: AuditLogger,
        answered_by: str | None = None,
        organization_id: str | None = None,
        ip_address: str | None = None,
        user: Any = None,
    ) -> dict[str, Any]:
        """Call the server's tool `name` for this connector's view: the MCP `CallToolResult`.

        Refused with `ConnectorViewRefusedError`, in order: a tool this connector does not
        allow, one the user has not approved or that changed since, one not visible to apps,
        an `answered_by` mark (a person answers a view's consent card), then a server slower
        than `call_timeout` or a result over `max_result_bytes`, never truncated. An
        always-allow never applies: the person's consent card is the approval. Each call,
        refused or not, is audited as `started_by="view"` with `organization_id`, `ip_address`,
        `answered_by`, the primary key of `user` as `user_id`, and that approval as `clearance`;
        a result whose `isError` is set is audited as a failure. The record's `error` is this
        library's words for its own refusal, and for any other error its class names and where
        it was raised, with no message. A logger that raises is logged so too, its event dropped.
        """
        audit = _ViewAudit(audit_logger, answered_by, organization_id, ip_address, user_id(user))
        started = time.perf_counter()
        try:
            result = await self._call_for_view(name, arguments, answered_by)
        except Exception as error:
            self._audit_view_call(audit, name, arguments, started, error=error)
            raise
        self._audit_view_call(audit, name, arguments, started, result=result)
        return result

    async def _call_for_view(
        self, name: str, arguments: Any, answered_by: str | None
    ) -> dict[str, Any]:
        if name not in self.allowed:
            raise ConnectorViewRefusedError(f"{name!r} is not one this connector allows.")
        entry = next((e for e in self.approved if e.name == name), None)
        if entry is None:
            raise ConnectorViewRefusedError(f"{name!r} is a tool the user has not approved.")
        leaf: Any = self.wrapped
        try:
            async with asyncio.timeout(self.limits.call_timeout):
                model, app_only = await list_connector_tools(leaf)
                live = next((t for t in (*model, *app_only) if t.name == name), None)
                if live is None or snapshot_tool(live) != entry:
                    raise ConnectorViewRefusedError(f"{name!r}: {_CHANGED}.")
                if not tool_visible_to(live, "app"):
                    raise ConnectorViewRefusedError(f"{name!r} is not visible to apps.")
                if answered_by is not None:
                    raise ConnectorViewRefusedError(
                        f"Only the user can approve {name}, not {answered_by}."
                    )
                result = await leaf.call_tool_for_app(name, arguments)
        except TimeoutError:
            raise ConnectorViewRefusedError(
                f"{name!r} did not answer within this connector's {self.limits.call_timeout:g} "
                "second deadline."
            ) from None
        size = len(to_json(result))
        if size > self.limits.max_result_bytes:
            raise ConnectorViewRefusedError(
                f"{name!r} produced a {size} byte result, over this connector's "
                f"{self.limits.max_result_bytes} byte ceiling. It was not truncated."
            )
        return result

    def _audit_view_call(
        self,
        audit: _ViewAudit,
        name: str,
        arguments: Any,
        started: float,
        *,
        result: dict[str, Any] | None = None,
        error: Exception | None = None,
    ) -> None:
        failure = None
        if isinstance(error, ConnectorViewRefusedError):
            failure = f"{type(error).__name__}: {error}"
        elif error is not None:
            failure = describe_failure(error)
        event = AuditEvent(
            tool_name=self.tool_name(name),
            arguments_repr=arguments_repr(arguments),
            duration_ms=(time.perf_counter() - started) * 1000,
            success=error is None and not (result or {}).get("isError"),
            error=failure,
            result_size=None if result is None else len(str(result)),
            organization_id=audit.organization_id,
            ip_address=audit.ip_address,
            answered_by=audit.answered_by,
            connector_id=self.connector_id,
            connector_host=self.host,
            started_by="view",
            user_id=audit.user_id,
            clearance=CallClearance.APPROVED,
        )
        try:
            audit.logger.record(event)
        except Exception as broken:
            logger.error(
                "audit logger %r raised while recording %r; event dropped: %s",
                type(audit.logger).__name__,
                event.tool_name,
                describe_failure(broken),
            )

    def _view_item(self, uri: str, contents: list[dict[str, Any]]) -> dict[str, Any]:
        if len(contents) != 1:
            raise ConnectorViewRefusedError(
                f"{uri!r} answered {len(contents)} content items; a view is exactly one."
            )
        item = contents[0]
        if item.get("mimeType") != _VIEW_MIME_TYPE:
            raise ConnectorViewRefusedError(
                f"{uri!r} answered {item.get('mimeType')!r}; a view is {_VIEW_MIME_TYPE}."
            )
        size = len(_view_html(uri, item))
        if size > self.limits.max_view_bytes:
            raise ConnectorViewRefusedError(
                f"{uri!r} is {size} bytes of HTML, over this connector's "
                f"{self.limits.max_view_bytes} byte view ceiling. It was not truncated."
            )
        return item

    def _shows_view(self, server_name: str, metadata: Any) -> bool:
        """Whether the record's own view is the one approved; a record without one never shows."""
        record = metadata.get(_MCP_APP) if isinstance(metadata, dict) else None
        uri = record.get("resource_uri") if isinstance(record, dict) else None
        return uri is not None and any(
            e.name == server_name and e.view_uri == uri for e in self.approved
        )

    async def _still_admitted(self, server_name: str, ctx: RunContext[Any]) -> bool:
        """Whether an always-allow still stands; raises when the connector is no longer theirs."""
        try:
            answer, reason = await self._recheck(server_name, ctx)
        except Exception as error:
            logger.warning(
                "Whether connector %s (%s) may still be called could not be checked: %s.",
                self.connector_id,
                self.host,
                describe_failure(error),
            )
            answer, reason = ConnectorCallAnswer.REFUSE, _UNCHECKED
        if answer is ConnectorCallAnswer.REFUSE:
            raise ToolFailed(
                f"{self.tool_name(server_name)} was not called, and its server was sent nothing. "
                f"Its connector left this run: {reason}. Do not call it again; tell the user."
            )
        return answer is ConnectorCallAnswer.GO

    async def _recheck(
        self, server_name: str, ctx: RunContext[Any]
    ) -> tuple[ConnectorCallAnswer, str]:
        """Asked before each call; a toolset built without a policy has nothing to ask again."""
        return ConnectorCallAnswer.GO, ""

    async def _listed(self, ctx: RunContext[Any]) -> dict[str, ToolsetTool[Any]]:
        """The server's tools, listed once per run; a failed listing is none, and says so."""
        if self._listing is None and self._left_as is None:
            try:
                self._listing = await self.wrapped.get_tools(ctx)
            except Exception as error:
                self._left(error, during="listing its tools")
        return self._listing or {}

    def _left(self, error: Exception, *, during: str) -> None:
        self._left_as = "not_connected" if self._keyless else "unreachable"
        logger.warning(
            "Connector %s (%s) left the run: %s failed: %s.",
            self.connector_id,
            self.host,
            during,
            describe_failure(error),
        )

    def _unclosed(self, error: Exception) -> None:
        logger.warning(
            "Connector %s (%s) did not close cleanly: %s.",
            self.connector_id,
            self.host,
            describe_failure(error),
        )

    def _unconnected(self, reason: str) -> None:
        """Leaves the run before connecting: this run resolved no credential, so none is sent."""
        self._keyless, self._left_as = reason, "not_connected"
        logger.info("Connector %s (%s) left the run: not connected.", self.connector_id, self.host)

    def _reason(self, name: str, listed: dict[str, ToolsetTool[Any]]) -> str:
        if self._left_as == "not_connected":
            return self._keyless
        if self._left_as == "unreachable":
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
        """Fits, not app-only and approved; `test_connector_view_calls` tests the app-only one."""
        snapshot = snapshot_tool(tool_def)
        return self._fits(tool_def.name) and not snapshot.app_only and snapshot in self.approved

    def _lists(self, entry: ApprovedTool, current: set[ApprovedTool]) -> bool:
        """An approved model tool the run lacks; `test_connector_view_calls` tests app-only."""
        return self._fits(entry.name) and not entry.app_only and entry not in current

    def _runs_unasked(self, server_name: str, live: ToolDefinition | None) -> bool:
        """Unless approved as writing, only while `live`, as the server lists it, is read-only."""
        if server_name not in self.always_allowed:
            return False
        if any(e.name == server_name and e.read_only is False for e in self.approved):
            return True
        return live is not None and snapshot_tool(live).read_only is True

    def _offered(self, tool_def: ToolDefinition) -> ToolDefinition:
        asks = tool_def.kind == "function" and not self._runs_unasked(tool_def.name, tool_def)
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


def _without_view(result: ToolReturn[Any]) -> Any:
    """The result less its MCP App record: the tool keeps working as a plain result."""
    if not isinstance(result.metadata, dict) or _MCP_APP not in result.metadata:
        return result
    rest = {key: value for key, value in result.metadata.items() if key != _MCP_APP}
    if not rest and result.content is None:
        return result.return_value
    return replace(result, metadata=rest or None)


async def _with_listed_ui(leaf: Any, uri: str, item: dict[str, Any]) -> dict[str, Any]:
    """The item, its missing `_meta.ui` taken from the resource's listing entry when it has one."""
    meta = item.get("_meta") or {}
    if "ui" in meta:
        return item
    listed = {r.uri: r.metadata or {} for r in await leaf.list_resources()}
    if "ui" not in listed.get(uri, {}):
        return item
    return {**item, "_meta": {**meta, "ui": listed[uri]["ui"]}}


def _view_html(uri: str, item: dict[str, Any]) -> bytes:
    if "blob" in item:
        try:
            return base64.b64decode(item["blob"], validate=True)
        except (binascii.Error, ValueError, TypeError):
            raise ConnectorViewRefusedError(
                f"{uri!r} answered a blob that is not base64."
            ) from None
    if not isinstance(item.get("text"), str):
        raise ConnectorViewRefusedError(f"{uri!r} answered neither text nor a blob.")
    return item["text"].encode()


@dataclass(frozen=True)
class _ViewAudit:
    logger: AuditLogger
    answered_by: str | None
    organization_id: str | None
    ip_address: str | None
    user_id: str | None


__all__ = ["ConnectorToolset"]
