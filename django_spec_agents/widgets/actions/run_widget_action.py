from __future__ import annotations

import hashlib
import json
import logging
import time
from collections.abc import Iterable, Mapping
from dataclasses import replace
from typing import Any

from pydantic_ai.capabilities import AgentCapability
from pydantic_ai.tools import ToolDefinition
from pydantic_ai.toolsets import AbstractToolset

from django_spec_agents.policy.audit.types.audit_event import AuditEvent
from django_spec_agents.policy.audit.types.audit_logger import AuditLogger
from django_spec_agents.types.x_confirm_key import X_CONFIRM_KEY
from django_spec_agents.widgets.abstract_widget import AbstractWidget
from django_spec_agents.widgets.actions.types.action_binding import ActionBinding
from django_spec_agents.widgets.actions.types.action_consent import ActionConsent
from django_spec_agents.widgets.actions.types.action_result import ActionResult
from django_spec_agents.widgets.actions.types.action_status import ActionStatus
from django_spec_agents.widgets.actions.utils import binding_fault, parse_binding, typed_argument
from django_spec_agents.widgets.recipe.utils import find_pointer
from django_spec_agents.widgets.replay_tool_call import (
    _audit_event,
    _Outcome,
    _record,
    _replay,
    _Rules,
    replay_tool_call,
)
from django_spec_agents.widgets.types.replay_call import ReplayCall
from django_spec_agents.widgets.types.replay_mode import ReplayMode
from django_spec_agents.widgets.types.replay_status import ReplayStatus
from django_spec_agents.widgets.types.widget_scope import WidgetScope

logger = logging.getLogger(__name__)
_ANSWERED_BY_HOST = "host"


async def run_widget_action(
    widget: AbstractWidget,
    name: str,
    context: Mapping[str, Any],
    *,
    toolsets: Iterable[AbstractToolset[Any]],
    capabilities: Iterable[AgentCapability[Any]] = (),
    deps: Any,
    audit_logger: AuditLogger,
    consent: str | None = None,
    one_click: bool = False,
    prompts: Mapping[str, str] | None = None,
    organization_id: str | None = None,
) -> ActionResult:
    """Take one click on a saved widget: ask the viewer first, then call the bound tool.

    `name` and `context` are what the click sent. The tool comes from `widget.actions` alone,
    and only the context keys its binding names are read. Read `widget` through the policy's
    `visible`, and build `toolsets` and `deps` for the viewer, as for `replay_tool_call`.
    `capabilities` is the agent's, `[agent.root_capability]`: their tools and their hooks count.

    Without a `consent` that matches, it runs nothing and answers `CONSENT` with the card to
    show. Call it again with the card's token once the person agrees. The token covers the
    widget and its version, the viewer, the tool, its arguments and the prompt, so if any of
    them changed, it asks again. A hook that changes the arguments after the click is the
    exception: the tool runs with them. It works more than once: sent twice, the tool runs twice.

    `one_click=True` runs the tool on the first call and shows no card. Only the question goes:
    the checks, the viewer's permissions and the audit line stay. A tool that raises its own
    approval counts as approved. The line says `answered_by="host"`, since your code agreed and
    nobody was asked. Set it at each click, only for a binding your code wrote, never one a model
    proposed, and do not store it with the widget: nobody sees the arguments before they are used.

    `prompts` gives the host's own question for a tool, by the tool's name, as offered now or as
    it was bound. Where it has none, the tool's `x-confirm` text is used.
    """
    binding = _binding(widget, name)
    if binding is None:
        return ActionResult(ActionStatus.UNAVAILABLE)
    toolsets, capabilities = list(toolsets), list(capabilities)
    started = time.perf_counter()
    call = ReplayCall(binding.toolset, binding.tool)
    found = await _replay(toolsets, capabilities, call, deps, _NOTHING_RUNS)
    shared = widget.scope != WidgetScope.PERSONAL
    plan = _planned(binding, context, found, shared=shared)
    if isinstance(plan, _Outcome):
        duration_ms = (time.perf_counter() - started) * 1000
        _record(audit_logger, _audit_event(call, plan, deps, duration_ms, organization_id))
        return ActionResult(_status(plan.status))
    card = _card(widget, binding, *plan, deps, prompts or {})
    agreed = consent == card.token
    # `test_a_click_asks_first...` needs `agreed`, `test_one_click_runs...` needs `one_click`.
    if not (agreed or one_click):
        return ActionResult(ActionStatus.CONSENT, card)
    result = await replay_tool_call(
        toolsets,
        replace(call, arguments=card.arguments),
        deps,
        capabilities=capabilities,
        mode=ReplayMode.ACTION,
        consent=True,
        audit_logger=audit_logger if agreed else _Unasked(audit_logger),
        organization_id=organization_id,
    )
    return ActionResult(_status(result.status))


class _Unasked:
    """Marks each line as approved by the host in the person's place, then hands it on."""

    def __init__(self, audit_logger: AuditLogger) -> None:
        self._audit_logger = audit_logger

    def record(self, event: AuditEvent) -> None:
        _record(self._audit_logger, replace(event, answered_by=_ANSWERED_BY_HOST))


class _Nothing(_Rules):
    """Allows no call, so that a replay under it only finds the tool."""

    def allow(self, tool_def: ToolDefinition) -> bool:
        return False


_NOTHING_RUNS = _Nothing(consented=False, read_only_tools=frozenset(), guard=None)


def _binding(widget: AbstractWidget, name: str) -> ActionBinding | None:
    """The stored binding, `None` for a name with none or one this release cannot read."""
    if name not in widget.actions:
        return None
    try:
        return parse_binding(widget.actions[name])
    except ValueError:
        logger.warning("Widget %r holds an action that cannot be read", widget.pk)
        return None


def _planned(
    binding: ActionBinding, context: Mapping[str, Any], found: _Outcome, *, shared: bool
) -> tuple[ToolDefinition, dict[str, Any]] | _Outcome:
    """The tool and this click's arguments, or why there is no call to ask about."""
    if found.definitions is None:
        return found
    declared, *_, tool = found.definitions
    for definition in found.definitions:
        if fault := binding_fault(binding, definition, shared=shared):
            return _Outcome(ReplayStatus.UNAVAILABLE, detail=fault, tool_def=declared)
    arguments = dict(binding.fixed)
    sent = dict(context) if isinstance(context, Mapping) else {}
    for argument, pointer in binding.context.items():
        try:
            container, key = find_pointer(sent, pointer)
        except ValueError:
            detail = f"the click sent nothing for {argument!r}"
            return _Outcome(ReplayStatus.FAILED, detail=detail, tool_def=declared)
        arguments[argument] = typed_argument(container[key], argument, tool)
    return tool, arguments


def _card(
    widget: AbstractWidget,
    binding: ActionBinding,
    tool: ToolDefinition,
    arguments: dict[str, Any],
    deps: Any,
    prompts: Mapping[str, str],
) -> ActionConsent:
    """What the person is shown, under a token that changes with anything they would be told."""
    own = tool.parameters_json_schema.get(X_CONFIRM_KEY)
    fallback = prompts.get(binding.tool, own if isinstance(own, str) else None)
    prompt = prompts.get(tool.name, fallback)
    call = [
        widget._meta.label,
        str(widget.pk),
        widget.version,
        str(getattr(getattr(deps, "user", None), "pk", None)),
        binding.toolset,
        tool.name,
        arguments,
        prompt,
    ]
    token = hashlib.sha256(json.dumps(call, sort_keys=True).encode()).hexdigest()
    return ActionConsent(token=token, tool=tool.name, arguments=arguments, prompt=prompt)


def _status(status: ReplayStatus) -> ActionStatus:
    """A tool the browser runs is none that a click can call."""
    return ActionStatus.UNAVAILABLE if status == ReplayStatus.CLIENT else ActionStatus(status)


__all__ = ["run_widget_action"]
