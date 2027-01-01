from __future__ import annotations

import copy
from collections.abc import Iterable, Mapping
from typing import Any

from asgiref.sync import sync_to_async
from django.db import transaction
from django.http import HttpRequest
from pydantic_ai.capabilities import AgentCapability
from pydantic_ai.toolsets import AbstractToolset

from django_spec_agents.utils import (
    sync_answer,
    write_database,
)
from django_spec_agents.widgets.actions.types.action_binding import ActionBinding
from django_spec_agents.widgets.actions.utils import binding_fault, parse_binding
from django_spec_agents.widgets.invalid_widget_error import InvalidWidgetError
from django_spec_agents.widgets.replay_tool_call import _NOTHING_RUNS, _replay
from django_spec_agents.widgets.types.replay_call import ReplayCall
from django_spec_agents.widgets.types.widget_mode import WidgetMode
from django_spec_agents.widgets.types.widget_policy import WidgetPolicy
from django_spec_agents.widgets.types.widget_scope import WidgetScope
from django_spec_agents.widgets.types.widget_t import WidgetT
from django_spec_agents.widgets.widget_write_refused_error import WidgetWriteRefusedError


async def change_widget_scope(
    policy: WidgetPolicy[WidgetT],
    request: HttpRequest,
    widget: WidgetT,
    scope: WidgetScope,
    *,
    toolsets: Iterable[AbstractToolset[Any]],
    deps: Any,
    capabilities: Iterable[AgentCapability[Any]] = (),
) -> WidgetT:
    """Share `widget` or take it back, changing nothing but its scope, and return that row.

    The row keeps its id, its pins, `saved_by`, `saved_at` and `version`. The `widget` passed
    in only names the row, and is left as it was. The scope it already has changes nothing and
    is answered as a change would be, after `can_write` of the row.

    To share, `can_write` is asked of the stored row and of the result, and
    `allows_shared_snapshot` of a snapshot. Each button is then looked up in `toolsets`, built
    for the sharer as for `run_widget_action`, and none is called. To take it back, `can_write`
    is asked of the stored shared row alone, and `keeps_viewer` of the result. The row is
    locked while it is judged again and written, after the buttons were checked.

    The row is read, locked and written on the database `router.db_for_write` names for
    `widget`, so a replica it was read from is not asked about it.

    Raises `WidgetWriteRefusedError` when `can_write` or the snapshot rule refuses, and
    `InvalidWidgetError` with field `scope` for a frozen path (code `frozen_path`), a button that
    would stop working once shared (`unavailable_button`), or a `keeps_viewer` that answers no
    (`no_viewer`). Raises the model's `DoesNotExist` when the row is gone. The database work runs
    in a thread, so a sync caller uses `async_to_sync`.
    """
    if scope not in list(WidgetScope):
        raise InvalidWidgetError("The scope is personal or shared.", field="scope")
    toolsets, capabilities = list(toolsets), list(capabilities)
    stored = await sync_to_async(_judged, thread_sensitive=True)(policy, request, widget, scope)
    if stored.scope == scope:
        return stored
    if scope == WidgetScope.SHARED:
        await _check_buttons(_bindings(stored.actions), toolsets, capabilities, deps)
    write = sync_to_async(_write, thread_sensitive=True)
    written = await write(policy, request, widget, scope, stored.actions)
    if written is None:
        return await change_widget_scope(
            policy, request, widget, scope, toolsets=toolsets, deps=deps, capabilities=capabilities
        )
    return written


def _write(
    policy: WidgetPolicy[WidgetT],
    request: HttpRequest,
    widget: WidgetT,
    scope: WidgetScope,
    checked: Mapping[str, Any],
) -> WidgetT | None:
    """The row with `scope`, judged again under the lock; `None` where its buttons changed."""
    using = write_database(widget)
    with transaction.atomic(using=using):
        stored = _judged(policy, request, widget, scope, locked_on=using)
        if stored.scope == scope:
            return stored
        if stored.actions != checked:
            return None
        stored.scope = scope
        stored.save(using=using, update_fields=["scope"])
        return stored


def _judged(
    policy: WidgetPolicy[WidgetT],
    request: HttpRequest,
    widget: WidgetT,
    scope: WidgetScope,
    *,
    locked_on: str | None = None,
) -> WidgetT:
    """The stored row, once every question but the buttons' allows `scope` for it."""
    rows = type(widget)._base_manager.using(locked_on or write_database(widget))
    stored = (rows.select_for_update() if locked_on else rows).filter(pk=widget.pk).first()
    if stored is None:
        raise type(widget).DoesNotExist("The widget is gone.")
    if not sync_answer(policy.can_write(request, stored)):
        raise WidgetWriteRefusedError("This caller may not change the widget's scope.")
    if stored.scope == scope:
        return stored
    result = copy.copy(stored)
    result.scope = scope
    if scope == WidgetScope.PERSONAL:
        if not sync_answer(policy.keeps_viewer(request, result)):
            raise InvalidWidgetError(
                "Nobody would see the widget once it is personal, so delete it instead.",
                field="scope",
                code="no_viewer",
            )
        return stored
    if not sync_answer(policy.can_write(request, result)):
        raise WidgetWriteRefusedError("This caller may not change the widget's scope.")
    snapshot = result.mode == WidgetMode.SNAPSHOT
    if snapshot and not sync_answer(policy.allows_shared_snapshot(request, result)):
        raise WidgetWriteRefusedError("A snapshot may not be shared here.")
    result._check(result.mode)
    return stored


def _bindings(actions: Mapping[str, Any]) -> dict[str, ActionBinding]:
    """The stored buttons, which the row's own check has already read."""
    return {name: parse_binding(document) for name, document in actions.items()}


async def _check_buttons(
    bindings: Mapping[str, ActionBinding],
    toolsets: list[AbstractToolset[Any]],
    capabilities: list[AgentCapability[Any]],
    deps: Any,
) -> None:
    """Refuses the first button a viewer's click would find `unavailable`, by its name."""
    for name, binding in bindings.items():
        call = ReplayCall(binding.toolset, binding.tool)
        found = await _replay(toolsets, capabilities, call, deps, _NOTHING_RUNS)
        if found.definitions is None:
            fault = "its tool cannot be reached with your tools"
        else:
            faults = (binding_fault(binding, tool, shared=True) for tool in found.definitions)
            fault = next((fault for fault in faults if fault), None)
        if fault:
            raise InvalidWidgetError(
                f'The button "{name}" would stop working once shared: {fault}. Saving the '
                "widget again as shared, from the chat, may bind the button another way.",
                field="scope",
                code="unavailable_button",
            )


__all__ = ["change_widget_scope"]
