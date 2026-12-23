from __future__ import annotations

import copy
import json
import re
from typing import Any

from asgiref.sync import sync_to_async
from django.core.exceptions import ImproperlyConfigured, PermissionDenied
from django.http import HttpRequest
from django_service_specs import NON_FIELD_ERRORS, Impersonating
from django_spec_mcp import JsonRpcError, JsonRpcErrorCode
from pydantic_ai import ModelRetry, ToolFailed
from pydantic_ai.messages import ToolReturn
from pydantic_ai.tools import ToolDefinition
from pydantic_ai.toolsets import AbstractToolset, ToolsetTool
from pydantic_core import SchemaValidator, core_schema

from django_spec_agents.integrations.utils import tool_pages
from django_spec_agents.types.destructive_metadata_key import DESTRUCTIVE_METADATA_KEY
from django_spec_agents.types.unavailable_instruction import UNAVAILABLE_INSTRUCTION

# A no-op validator: the parameter schemas advertised to the model come verbatim
# from the server's ``tools/list`` (advisory, not a Pydantic model), and the real
# validation is the server's own at call time, the same split the HTTP
# transport has.
_TOOL_ARGS_VALIDATOR = SchemaValidator(schema=core_schema.any_schema())


def _unavailable_instruction(unavailable: dict[str, Any]) -> str:
    """The heading, then one line per tool left out: its name and its ``reason``."""
    lines = [UNAVAILABLE_INSTRUCTION]
    lines.extend(f"  - `{name}`: {affordance.reason}" for name, affordance in unavailable.items())
    return "\n".join(lines)


_META_KEY = "meta"
_MCP_APP_KEY = "mcp_app"
_ANNOTATIONS_KEY = "annotations"


def _tool_meta(tool_def: ToolDefinition) -> dict[str, Any]:
    """The tool's ``_meta`` as the definition carries it, ``{}`` when it had none."""
    meta = (tool_def.metadata or {}).get(_META_KEY)
    return meta if isinstance(meta, dict) else {}


def _visible_to(tool_def: ToolDefinition, audience: str) -> bool:
    """Whether ``_meta.ui.visibility`` lets ``audience`` see the tool; unsaid is everyone."""
    ui = _tool_meta(tool_def).get("ui")
    visibility = ui.get("visibility") if isinstance(ui, dict) else None
    return audience in visibility if isinstance(visibility, list) else True


def _app_resource_uri(tool_def: ToolDefinition) -> str | None:
    """The ``ui://`` view the tool renders with, from ``_meta.ui`` or the deprecated flat key."""
    meta = _tool_meta(tool_def)
    ui = meta.get("ui")
    uri = ui.get("resourceUri") if isinstance(ui, dict) else meta.get("ui/resourceUri")
    return uri if isinstance(uri, str) else None


def _parse_tool_error(result: dict[str, Any]) -> dict[str, Any]:
    """Extract the ``{"error": {...}}`` payload from an ``isError`` result."""
    content = result.get("content") or []
    text: Any = content[0].get("text", "") if content else ""
    try:
        error = json.loads(text)["error"]
    except (ValueError, KeyError, TypeError):
        return {"type": "unknown", "message": str(text) or "tool error"}
    return error if isinstance(error, dict) else {"type": "unknown", "message": str(error)}


def _tool_value(result: dict[str, Any]) -> Any:
    """The value a successful result hands the model."""
    if "structuredContent" in result:
        return result["structuredContent"]
    content = result.get("content")
    if not (isinstance(content, list) and len(content) == 1 and content[0].get("type") == "text"):
        return content
    text: str = content[0].get("text", "")
    try:
        return json.loads(text)
    except ValueError:
        return text


# The error keys that name a failure, in suffix order, with the label each is
# written under. ``code`` is a refusal's stable name (the server sends it for an
# ``ActionUnavailable``).
_FAILURE_LABELS: tuple[tuple[str, str], ...] = (("code", "code"),)


def _failure_message(error: dict[str, Any]) -> str:
    """Compose the ``ToolFailed`` text: the server's sentence, then what names it."""
    message: str = str(error.get("message") or "tool error")
    labels: list[str] = [
        f"{label}: {error[key]}" for key, label in _FAILURE_LABELS if error.get(key)
    ]
    if not labels:
        return message
    return f"{message} ({', '.join(labels)})"


def _missing_input_prompt(error: dict[str, Any]) -> str:
    """Compose the ``ModelRetry`` text for ``input_required``."""
    message: str = str(error.get("message") or "additional input required")
    requested: Any = error.get("requestedInput")
    if not requested:
        return message
    names: str = ", ".join(f"`{name}`" for name in requested)
    return f"{message} Call this tool again, additionally supplying: {names}."


def _retry_message(
    message: str,
    detail: Any,
    *,
    available: list[str] | None = None,
) -> str:
    """Compose the ``ModelRetry`` text: the server's message, plus the helpful detail."""
    if available is not None:
        names: str = ", ".join(sorted(available)) or "none"
        return f"{message}. Available tools: {names}."
    if not detail or _message_says(message, detail):
        return message
    return f"{message}: {json.dumps(detail, default=str)}"


def _message_says(message: str, detail: Any) -> bool:
    """Whether every name the detail carries appears in the message as a token."""
    names: list[str] = _detail_names(detail)
    return all(_names_token(message, name) for name in names)


def _detail_names(detail: Any, *, under_a_field: bool = False) -> list[str]:
    """What a detail names: every dict key at any depth, and the strings under none."""
    if isinstance(detail, dict):
        names: list[str] = []
        for key, value in detail.items():
            is_field: bool = str(key) != NON_FIELD_ERRORS
            if is_field:
                names.append(str(key))
            names.extend(_detail_names(value, under_a_field=is_field))
        return names
    if isinstance(detail, list):
        return [
            name for item in detail for name in _detail_names(item, under_a_field=under_a_field)
        ]
    return [] if under_a_field else [str(detail)]


def _names_token(message: str, name: str) -> bool:
    """Whether ``name`` appears in ``message`` with no word character either side."""
    return re.search(rf"(?<!\w){re.escape(name)}(?!\w)", message) is not None


class MCPToolset(AbstractToolset[Any]):
    """Exposes a django-spec-mcp ``MCPServer``'s tools as a Pydantic-AI toolset.

    Built per request, so the agent acts as the request's logged-in user, or as
    ``ctx.deps.principal`` where the run has one. Both
    schemas and execution route through django-spec-mcp's public in-process
    surface (``MCPServer.list_tools`` / ``acall_tool``), so the advertised
    parameters, the kernel's argument validation and the spec's permissions
    match the HTTP transport exactly, without the network hop. Tool definitions carry the default
    ``kind="function"``, the in-process kind the run loop calls itself; an
    ``external`` tool would instead be deferred to the client and never run.

    **Definitions once, availability every step.** django-spec-mcp leaves a tool
    out of ``tools/list`` while an operation-scope affordance refuses it, and
    whether one does can change mid-run — an admin closes the books. So the
    definitions are listed once, with every tool the user may see, and each step
    asks django-spec-mcp which of them a fresh listing would leave out
    (``aunavailable_tools``):
    those are not offered that step, and the instructions name
    each with its ``reason``, so a model asked for one can say why rather than
    guess or deny the operation exists. A server declaring no such condition
    answers that without leaving the event loop.

    **A run with a principal is asked about as that principal**, never as the
    request's user alone. django-spec-mcp asks a spec's permissions of every link
    of a named agent's ``ActingFor``, and runs an ``Impersonating`` as its subject
    once ``SERVICE_SPECS_IMPERSONATION_POLICY`` agrees; until it does, the run is
    offered no tool. A result in an impersonated run carries no MCP App record,
    since ``call_tool_for_app`` and ``read_resource_for_app`` stay the viewer's.

    Failures split five ways, along MCP's protocol-vs-tool boundary:

    - JSON-RPC ``-32602`` and tool-level ``validation_error`` and
      ``input_required`` results raise ``pydantic_ai.ModelRetry``, so the model
      calls again with the field errors fixed or the missing input supplied,
      instead of the run dying;
    - every other tool-level failure (``service_error``, ``not_found``, a
      timeout, an oversized result) raises ``pydantic_ai.ToolFailed``, so the
      model reads the sentence and the call is recorded ``outcome="failed"``;
    - a ``permission_denied`` result, which a server opted into
      ``DENIALS_AS_TOOL_ERRORS`` sends for a refusal after its ``scopes`` check,
      raises ``ToolFailed`` worded as ``ToolFailurePolicy`` words a denial of
      the caller in process, so the call fails and the run goes on;
    - a permission refusing the user (``-32006``) raises Django's
      ``PermissionDenied``, which ``ToolFailurePolicy`` passes through by
      default, so the run ends: the wire carries no stage, so a refusal of the
      caller cannot be told from one of a row;
    - every other protocol fault raises ``RuntimeError``: auth, rate limits,
      and an internal error (``-32603``), which is also the answer to a
      service asking for an input its spec does not declare in ``reads=``,
      since no answer to it could reach the service. ``ToolFailurePolicy``
      converts it to a failed call, so the run goes on.

    Running in process, the server has no client to ask, so a service's
    ``AdditionalInputRequired`` for inputs its spec declares arrives degraded,
    as ``input_required``.

    The mapping is the one ``spec_tools`` applies to the same exceptions raised
    in process, except for a selector's ``AdditionalInputRequired``:
    django-spec-mcp builds no input round for a selector, so it arrives as a
    service error and raises ``ToolFailed``, where ``spec_tools`` raises
    ``ModelRetry``; and for a ``PermissionDenied`` the service raises, which
    ends the run in process but arrives as ``permission_denied`` from a server
    answering denials as results. A refusal reads identically through both:
    ``The books are closed. (code: books_closed)``.

    Args:
        server: The django-spec-mcp ``MCPServer`` whose registry is bridged.
        request: The request carried into every call; its ``user`` is the
            acting user of a run with no ``principal``.
        exclude_names: Names the ``@tool`` registry has already claimed. A
            colliding server tool is skipped, so the registry wins — the rule
            ``build_tool_catalog`` applies — because pydantic-ai raises
            ``UserError`` for a duplicate name at run time.
        max_retries: Per-tool retry budget: how many times a ``ModelRetry`` is
            fed back to the model before the run aborts. The default matches
            pydantic-ai's own function-tool default.
    """

    def __init__(
        self,
        server: Any,
        request: HttpRequest,
        *,
        exclude_names: frozenset[str] = frozenset(),
        max_retries: int = 1,
    ) -> None:
        self._server = server
        self._request = request
        self._exclude_names = exclude_names
        self._max_retries = max_retries
        # One listing per caller: what a server lists, and its schemas, may depend on who asks.
        self._listings: list[tuple[Any, list[ToolDefinition]]] = []

    @property
    def id(self) -> str | None:
        return "mcp"

    async def get_tools(self, ctx: Any) -> dict[str, ToolsetTool[Any]]:
        """The tools this step may call: every definition, less the unavailable.

        Definitions come from django-spec-mcp's ``tools/list`` once per caller of
        this toolset. Availability is asked again here every step, because
        pydantic-ai calls this once per step and a condition may flip between
        two: offering a tool django-spec-mcp would leave out only invites a refusal, and
        withholding one that became available hides an operation the model could
        now perform. The call enforces every condition whatever was offered.
        """
        caller = self._caller(ctx)
        try:
            tool_defs = await self._tool_defs_for(caller)
        except PermissionDenied:
            return {}
        unavailable = await self._unavailable_tools(caller)
        return {
            tool_def.name: ToolsetTool(
                toolset=self,
                tool_def=tool_def,
                max_retries=self._max_retries,
                args_validator=_TOOL_ARGS_VALIDATOR,
            )
            for tool_def in tool_defs
            if tool_def.name not in unavailable and _visible_to(tool_def, "model")
        }

    async def get_instructions(self, ctx: Any) -> str | None:
        """Name each tool left out this step, with the reason its condition gives.

        ``get_tools`` withholds such a tool, so without this the model sees
        neither it nor any sign it exists, and a user asking for it gets a guess
        where a sentence was available. ``None`` when nothing is left out, which
        is every step for a server declaring no operation condition.

        Asked separately from ``get_tools``, as the spec-tools route asks: the
        run context carries no key that could safely scope one answer to one
        step, and asking twice costs a second evaluation of conditions that read
        only seeds. A condition flipping between the two reads can leave one
        step's tools and instructions disagreeing about a tool; the call's own
        enforcement is authoritative either way.
        """
        unavailable = await self._unavailable_tools(self._caller(ctx))
        if not unavailable:
            return None
        return _unavailable_instruction(unavailable)

    def _caller(self, ctx: Any) -> Any:
        """Whom the server is asked about: the run's ``principal``, else the request's user."""
        deps = getattr(ctx, "deps", None)
        principal = getattr(deps, "principal", None)
        if principal is None:
            return self._request.user
        if isinstance(principal, Impersonating) and principal.actor != getattr(deps, "user", None):
            raise ImproperlyConfigured(
                "MCPToolset: this run's deps.principal is an Impersonating whose actor is not "
                "deps.user. Set user to the actor: the run's thread, memory and spend are theirs."
            )
        return principal

    async def _tool_defs_for(self, caller: Any) -> list[ToolDefinition]:
        """``caller``'s listing, fetched off the event loop the first time it is asked for."""
        known = self._listed(caller)
        if known is None:
            known = await sync_to_async(self._load_tool_defs)(caller)
            self._listings.append((caller, known))
        return known

    def _listed(self, caller: Any) -> list[ToolDefinition] | None:
        """The listing already fetched for ``caller``, by identity, or ``None``."""
        return next((defs for asked, defs in self._listings if asked is caller), None)

    async def _unavailable_tools(self, caller: Any) -> dict[str, Any]:
        """Each tool django-spec-mcp would leave out of a listing now, with the condition."""
        unavailable: dict[str, Any] = await self._server.aunavailable_tools(
            user=caller, request=self._request
        )
        return {
            name: affordance
            for name, affordance in unavailable.items()
            if name not in self._exclude_names
        }

    def _load_tool_defs(self, caller: Any) -> list[ToolDefinition]:
        """Page through django-spec-mcp's ``tools/list``, mapping each tool to a def."""
        defs: list[ToolDefinition] = []
        for page in tool_pages(self._server, user=caller, request=self._request):
            for tool in page["tools"]:
                if tool["name"] in self._exclude_names:
                    continue
                annotations = tool.get("annotations") or {}
                metadata: dict[str, Any] = {}
                if annotations:
                    metadata[_ANNOTATIONS_KEY] = dict(annotations)
                if (
                    annotations
                    and annotations.get("readOnlyHint") is not True
                    and annotations.get("destructiveHint") is not False
                ):
                    metadata[DESTRUCTIVE_METADATA_KEY] = True
                if isinstance(tool.get("_meta"), dict):
                    metadata[_META_KEY] = tool["_meta"]
                output_schema = tool.get("outputSchema")
                defs.append(
                    ToolDefinition(
                        name=tool["name"],
                        description=tool.get("description"),
                        parameters_json_schema=tool["inputSchema"],
                        metadata=metadata or None,
                        return_schema=output_schema,
                        include_return_schema=output_schema is not None,
                    )
                )
        return defs

    async def call_tool(
        self,
        name: str,
        tool_args: dict[str, Any],
        ctx: Any,
        tool: Any,
    ) -> Any:
        caller = self._caller(ctx)
        result = await self._server.acall_tool(name, tool_args, user=caller, request=self._request)
        if isinstance(result, JsonRpcError):
            if result.code == JsonRpcErrorCode.INVALID_PARAMS:
                # `-32602` is a call the service could not dispatch: an unknown tool or bad args.
                raise ModelRetry(
                    _retry_message(
                        result.message,
                        (result.data or {}).get("detail"),
                        available=self._advertised_names(name, caller),
                    )
                )
            if result.code == JsonRpcErrorCode.FORBIDDEN:
                raise PermissionDenied(f"MCP tool {name!r} failed: {result.message}")
            raise RuntimeError(f"MCP tool {name!r} failed: {result.message}")
        if result.get("isError"):
            error = _parse_tool_error(result)
            error_type: Any = error.get("type")
            if error_type == "validation_error":
                retry = _retry_message(
                    error.get("message", "invalid arguments"),
                    error.get("detail"),
                )
                raise ModelRetry(retry)
            if error_type == "input_required":
                prompt = _missing_input_prompt(error)
                raise ModelRetry(prompt)
            if error_type == "permission_denied":
                raise ToolFailed(f"The {name} tool refused the call: {_failure_message(error)}")
            failure = _failure_message(error)
            raise ToolFailed(failure)
        value = _tool_value(result)
        resource_uri = None if tool is None else _app_resource_uri(tool.tool_def)
        if resource_uri is None or isinstance(caller, Impersonating):
            return value
        app = {
            "resource_uri": resource_uri,
            "tool_input": copy.deepcopy(tool_args),
            "result": result,
            "toolset_id": self.id,
        }
        return ToolReturn(return_value=value, metadata={_MCP_APP_KEY: app})

    async def call_tool_for_app(
        self, name: str, arguments: dict[str, Any] | None = None
    ) -> dict[str, Any] | JsonRpcError:
        """Call a tool for an MCP App page as the request user; -32602 if not app-visible."""
        if arguments is None:
            arguments = {}
        elif not isinstance(arguments, dict):
            return JsonRpcError(JsonRpcErrorCode.INVALID_PARAMS, "Tool arguments must be an object")
        tool_defs = await self._tool_defs_for(self._request.user)
        tool_def = next((d for d in tool_defs if d.name == name), None)
        if tool_def is None or not _visible_to(tool_def, "app"):
            return JsonRpcError(
                JsonRpcErrorCode.INVALID_PARAMS, f"Tool {name!r} is not available to apps"
            )
        return await self._server.acall_tool(
            name, arguments, user=self._request.user, request=self._request
        )

    async def read_resource_for_app(self, uri: str) -> dict[str, Any] | JsonRpcError:
        """Read a resource for an MCP App page as the request's user, in wire form."""
        return await self._server.aread_resource(
            uri, user=self._request.user, request=self._request
        )

    def _advertised_names(self, name: str, caller: Any) -> list[str] | None:
        """The tools ``caller`` is offered, when the failure looks like a bad name."""
        tool_defs = self._listed(caller)
        if tool_defs is None:
            return None
        names: list[str] = [d.name for d in tool_defs if _visible_to(d, "model")]
        return None if name in names else names


__all__ = ["MCPToolset"]
