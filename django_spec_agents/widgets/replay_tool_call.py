from __future__ import annotations

import inspect
import logging
import time
from collections.abc import Collection, Iterable, Mapping
from copy import deepcopy
from dataclasses import dataclass, replace
from typing import Any
from uuid import uuid4

from pydantic_ai import ApprovalRequired, RunContext, ToolReturn
from pydantic_ai.capabilities import AbstractCapability, AgentCapability
from pydantic_ai.exceptions import SkipToolExecution
from pydantic_ai.messages import tool_return_ta
from pydantic_ai.tools import ToolDefinition
from pydantic_ai.toolsets import (
    AbstractToolset,
    CombinedToolset,
    FunctionToolset,
    ToolsetTool,
    WrapperToolset,
)

from django_spec_agents.policy.audit.types.audit_event import AuditEvent
from django_spec_agents.policy.audit.types.audit_logger import AuditLogger
from django_spec_agents.policy.audit.utils import (
    acting_user_id,
    agent_chain,
    arguments_repr,
    clearance,
    impersonated_subject,
)
from django_spec_agents.policy.connector_marker import connector_marker
from django_spec_agents.policy.failure.describe_failure import describe_failure
from django_spec_agents.policy.guard.tool_guard import ToolGuard
from django_spec_agents.policy.guard.types.tool_guard_config import ToolGuardConfig
from django_spec_agents.registry.tool_registry import ToolRegistry
from django_spec_agents.types.self_gated_metadata_key import SELF_GATED_METADATA_KEY
from django_spec_agents.widgets.types.replay_call import ReplayCall
from django_spec_agents.widgets.types.replay_mode import ReplayMode
from django_spec_agents.widgets.types.replay_result import ReplayResult
from django_spec_agents.widgets.types.replay_status import ReplayStatus
from django_spec_agents.widgets.unrun_context import unrun_context
from django_spec_agents.widgets.unrun_hooks import UnrunHooks
from django_spec_agents.widgets.unrun_toolset import UnrunToolset
from django_spec_agents.widgets.utils import (
    function_capabilities,
    is_denial,
    is_in_a_connector,
    warn_of_failure,
)

logger = logging.getLogger(__name__)
_STARTED_BY = "widget"


async def replay_tool_call(
    toolsets: Iterable[AbstractToolset[Any]],
    call: ReplayCall,
    deps: Any,
    *,
    capabilities: Iterable[AgentCapability[Any]] = (),
    mode: ReplayMode,
    audit_logger: AuditLogger,
    consent: bool = False,
    read_only_tools: Collection[str] = (),
    guard: ToolGuard | None = None,
    organization_id: str | None = None,
) -> ReplayResult:
    """Make one saved tool call as the viewer `deps` and `toolsets` were built for, with no run."""
    if call.side == "client":
        return ReplayResult(ReplayStatus.CLIENT)
    rules = _Rules(
        consented=mode == ReplayMode.ACTION and consent is True,
        read_only_tools=frozenset(read_only_tools),
        guard=guard,
    )
    impersonated, user_id = impersonated_subject(deps), acting_user_id(deps)
    started = time.perf_counter()
    toolsets = list(toolsets)
    outcome = await _replay(toolsets, list(capabilities), call, deps, rules)
    if outcome.status != ReplayStatus.CLIENT:
        duration_ms = (time.perf_counter() - started) * 1000
        event = _audit_event(call, outcome, deps, duration_ms, organization_id)
        _record(
            audit_logger,
            replace(event, impersonated=impersonated, user_id=user_id),
            # A connector that never opened has no tool, so the event does not name it.
            from_connector=is_in_a_connector(toolsets, call.toolset_id),
        )
    return ReplayResult(outcome.status, outcome.value)


@dataclass(frozen=True)
class _Rules:
    """What this call may do: its consent, the host's read-only names and the host's guard."""

    consented: bool
    read_only_tools: frozenset[str]
    guard: ToolGuard | None

    def allow(self, tool_def: ToolDefinition) -> bool:
        """A read that asks nobody always runs; anything else needs an action's consent."""
        return self.consented or (self._reads(tool_def) and not self._asks(tool_def))

    def _reads(self, tool_def: ToolDefinition) -> bool:
        """Named by the host, or hinted read-only with no contrary mark; silence is neither."""
        if tool_def.name in self.read_only_tools:
            return True
        annotations = (tool_def.metadata or {}).get("annotations")
        hinted = isinstance(annotations, Mapping) and annotations.get("readOnlyHint") is True
        unguarded = ToolGuard(ToolRegistry(), config=ToolGuardConfig())
        return hinted and not unguarded.requires_approval(tool_def)

    def _asks(self, tool_def: ToolDefinition) -> bool:
        """Whether a run would ask a person first: the toolset, the tool or the host's guard."""
        return (
            tool_def.kind == "unapproved"
            or bool((tool_def.metadata or {}).get(SELF_GATED_METADATA_KEY))
            or (self.guard is not None and self.guard.requires_approval(tool_def))
        )


# A tool as its toolset declares it, then as each step leaves it: a rule holds where all pass.
Definitions = tuple[ToolDefinition, ...]


@dataclass(frozen=True)
class _Outcome:
    """A replay's end, with what the audit line says. A tool the hooks offer has `definitions`.
    `approved` is whether consent let the call run, and `None` where nothing let it."""

    status: ReplayStatus
    value: Any = None
    detail: str | None = None
    tool_def: ToolDefinition | None = None
    received: Mapping[str, Any] | None = None
    definitions: Definitions | None = None
    approved: bool | None = None


class _Nothing(_Rules):
    """Allows no call, so that a replay under it only finds the tool."""

    def allow(self, tool_def: ToolDefinition) -> bool:
        return False


_NOTHING_RUNS = _Nothing(consented=False, read_only_tools=frozenset(), guard=None)


async def _replay(
    toolsets: list[AbstractToolset[Any]],
    capabilities: list[AgentCapability[Any]],
    call: ReplayCall,
    deps: Any,
    rules: _Rules,
) -> _Outcome:
    """Opens the call's toolset as a run would; a close that fails leaves the outcome standing."""
    outcome: _Outcome | None = None
    from_connector = False
    try:
        from_connector = is_in_a_connector(toolsets, call.toolset_id)
        found = _holding(toolsets, call.toolset_id)
        if found is None:
            detail = _unheld(toolsets, capabilities, call.toolset_id)
            return _Outcome(ReplayStatus.UNAVAILABLE, detail=detail)
        call_id = f"widget-{uuid4().hex}"
        ctx = unrun_context(toolsets, deps, capabilities, tool_call_id=call_id)
        hooks = await UnrunHooks.of(capabilities, ctx)
        async with UnrunToolset(found, hooks, ctx, from_connector=from_connector) as toolset:
            outcome = await _replay_in(toolset, call, ctx, rules, hooks)
    except Exception as error:
        if outcome is None:
            return _failure(call.tool_name, error, from_connector=from_connector)
        warn_of_failure(
            logger,
            error,
            "Closing toolset %r after a replay failed",
            call.toolset_id,
            from_connector=from_connector,
        )
    return outcome


def _unheld(
    toolsets: list[AbstractToolset[Any]],
    capabilities: list[AgentCapability[Any]],
    toolset_id: str | None,
) -> str:
    """Why `_holding` found none: it blames a function only for a toolset it did or may bring."""
    leaves: list[AbstractToolset[Any]] = []
    for toolset in toolsets:
        toolset.apply(leaves.append)
    named = [leaf for leaf in leaves if leaf.id == toolset_id]
    detail = f"not one toolset {toolset_id!r}"
    if toolset_id is None or len(named) > 1:
        return detail
    if named:
        return f"a capability given as a function brings {toolset_id!r}, and only a run calls it"
    given = any(not isinstance(capability, AbstractCapability) for capability in capabilities)
    if given or function_capabilities(leaves):
        detail += "; a capability given as a function, which only a run calls, may bring it"
    return detail


def _holding(
    toolsets: list[AbstractToolset[Any]], toolset_id: str | None
) -> AbstractToolset[Any] | None:
    """The one toolset of this id in its wrappers, unless a capability's function brings it."""
    holders: list[AbstractToolset[Any]] = []
    for toolset in toolsets:
        leaves: list[AbstractToolset[Any]] = []
        toolset.apply(leaves.append)
        holders.extend(toolset for leaf in leaves if leaf.id == toolset_id)
    if toolset_id is None or len(holders) != 1:
        return None
    kept = holders[0].visit_and_replace(
        lambda leaf: leaf if leaf.id == toolset_id else FunctionToolset()
    )
    return None if function_capabilities([kept]) else kept


async def _replay_in(
    toolset: UnrunToolset,
    call: ReplayCall,
    ctx: RunContext[Any],
    rules: _Rules,
    hooks: UnrunHooks,
) -> _Outcome:
    """Never raises, so an open session closes on an ordinary exit."""
    tool_def: ToolDefinition | None = None
    received: dict[str, Any] | None = None
    approved: bool | None = None
    try:
        call = replace(call, arguments=deepcopy(dict(call.arguments)))
        own = _named(await toolset.listed(), call.tool_name)
        if own is None:
            return _absent(toolset.source)
        tool_def = own.tool_def
        definitions = toolset.definitions(tool_def.name)
        if definitions is None:
            detail = f"a capability's `{toolset.hidden_by(tool_def.name)}` hides it"
            return _Outcome(ReplayStatus.REFUSED, detail=detail, tool_def=tool_def)
        if any(definition.kind == "external" for definition in definitions):
            return _Outcome(ReplayStatus.CLIENT)
        if not all(rules.allow(definition) for definition in definitions):
            detail = "it is not a read that asks nobody, and no person agreed to this call"
            return _Outcome(
                ReplayStatus.REFUSED, detail=detail, tool_def=tool_def, definitions=definitions
            )
        approved = rules.consented
        tool = toolset.offered(tool_def.name)
        ctx = replace(
            ctx,
            tool_name=tool_def.name,
            max_retries=tool.max_retries,
            tool_call_approved=rules.consented,
        )
        received = await _validated(tool, call.arguments, ctx)
        received = await hooks.arguments(tool.tool_def, call.arguments, received, ctx)
        value = _as_json(await toolset.call(tool_def.name, received, ctx))
        return _Outcome(
            ReplayStatus.OK, value=value, tool_def=tool_def, received=received, approved=approved
        )
    except Exception as error:
        return replace(
            _failure(
                call.tool_name,
                error,
                from_connector=toolset.from_connector or _is_marked(tool_def),
            ),
            tool_def=tool_def,
            received=received,
            approved=None if isinstance(error, ApprovalRequired) else approved,
        )


def _named(tools: dict[str, ToolsetTool[Any]], name: str) -> ToolsetTool[Any] | None:
    """The tool offered as `name`, or the same connector tool under the prefix it has now."""
    if name in tools:
        return tools[name]
    _, _, server_name = name.partition("__")
    for offered, tool in tools.items():
        connector = connector_marker(tool.tool_def)
        if connector and offered == f"{connector['prefix']}__{server_name}":
            return tool
    return None


def _is_marked(tool_def: ToolDefinition | None) -> bool:
    """Whether the tool was found and carries a connector's marker."""
    return tool_def is not None and connector_marker(tool_def) is not None


def _absent(toolset: AbstractToolset[Any] | None) -> _Outcome:
    """Why its toolset does not offer the tool; `None` is a toolset that a wrapper never asked."""
    if toolset is None:
        detail = "a capability's `get_wrapper_toolset` hides its toolset"
        return _Outcome(ReplayStatus.REFUSED, detail=detail)
    left = _left(toolset)
    if left == "not_connected":
        return _Outcome(ReplayStatus.REFUSED, detail="its connector is not connected")
    if left is not None:
        return _Outcome(ReplayStatus.FAILED, detail="its connector could not be reached")
    return _Outcome(ReplayStatus.UNAVAILABLE, detail="its toolset no longer offers it")


def _left(toolset: AbstractToolset[Any]) -> str | None:
    """`ConnectorToolset.left`, read by name: importing connectors needs the app registry."""
    left: str | None = getattr(toolset, "left", None)
    if left is not None:
        return left
    inner: list[AbstractToolset[Any]] = []
    if isinstance(toolset, WrapperToolset):
        inner = [toolset.wrapped]
    elif isinstance(toolset, CombinedToolset):
        inner = list(toolset.toolsets)
    return next((found for child in inner if (found := _left(child)) is not None), None)


async def _validated(
    tool: ToolsetTool[Any], arguments: Mapping[str, Any], ctx: RunContext[Any]
) -> dict[str, Any]:
    """The arguments as a run validates them before it calls the tool."""
    validated: dict[str, Any] = tool.args_validator.validate_python(dict(arguments))
    if tool.args_validator_func is not None:
        checked = tool.args_validator_func(ctx, **validated)
        if inspect.isawaitable(checked):
            await checked
    return validated


def _as_json(returned: Any) -> Any:
    """What the model would have been sent, encoded by pydantic-ai as a stored result is."""
    value = returned.return_value if isinstance(returned, ToolReturn) else returned
    return tool_return_ta.dump_python(value, mode="json", by_alias=True)


def _failure(tool_name: str, error: Exception, *, from_connector: bool) -> _Outcome:
    """A denial, a hook's skip or an unanswered approval is a refusal; the rest is logged."""
    detail = f"{type(error).__name__}: {error}"
    if isinstance(error, (ApprovalRequired, SkipToolExecution)) or is_denial(error):
        return _Outcome(ReplayStatus.REFUSED, detail=detail)
    warn_of_failure(
        logger, error, "Replaying tool %r failed", tool_name, from_connector=from_connector
    )
    return _Outcome(ReplayStatus.FAILED, detail=detail)


def _audit_event(
    call: ReplayCall,
    outcome: _Outcome,
    deps: Any,
    duration_ms: float,
    organization_id: str | None,
) -> AuditEvent:
    tool_def = outcome.tool_def
    connector = {} if tool_def is None else connector_marker(tool_def) or {}
    arguments = call.arguments if outcome.received is None else outcome.received
    ok, approved = outcome.status == ReplayStatus.OK, outcome.approved
    connector_id = connector.get("id")
    return AuditEvent(
        tool_name=call.tool_name if tool_def is None else tool_def.name,
        arguments_repr=arguments_repr(dict(arguments)),
        duration_ms=duration_ms,
        success=ok,
        error=None if ok else f"{outcome.status}: {outcome.detail}",
        result_size=len(str(outcome.value)) if ok else None,
        organization_id=organization_id,
        ip_address=getattr(deps, "ip_address", None),
        connector_id=connector_id,
        connector_host=connector.get("host"),
        started_by=_STARTED_BY,
        chain=agent_chain(deps),
        impersonated=impersonated_subject(deps),
        user_id=acting_user_id(deps),
        clearance=(
            None if approved is None else clearance(approved=approved, connector_id=connector_id)
        ),
    )


def _record(audit_logger: AuditLogger, event: AuditEvent, *, from_connector: bool = False) -> None:
    """A sink that raises loses its line only; a connector's error, which it may quote, is cut."""
    try:
        audit_logger.record(event)
    except Exception as broken:
        if not (from_connector or event.connector_id is not None):
            logger.exception(
                "audit logger %r raised while recording %r; event dropped",
                type(audit_logger).__name__,
                event.tool_name,
            )
        else:
            logger.error(
                "audit logger %r raised while recording %r; event dropped: %s",
                type(audit_logger).__name__,
                event.tool_name,
                describe_failure(broken),
            )


__all__ = ["replay_tool_call"]
