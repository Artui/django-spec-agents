from __future__ import annotations

import copy

from django.db.models import F
from django.http import HttpRequest
from django.utils import timezone

from django_spec_agents.widgets.abstract_widget import AbstractWidget
from django_spec_agents.widgets.invalid_widget_error import InvalidWidgetError
from django_spec_agents.widgets.recipe import dump_recipe
from django_spec_agents.widgets.types.widget_draft import WidgetDraft
from django_spec_agents.widgets.types.widget_mode import WidgetMode
from django_spec_agents.widgets.types.widget_policy import WidgetPolicy
from django_spec_agents.widgets.types.widget_scope import WidgetScope
from django_spec_agents.widgets.types.widget_t import WidgetT
from django_spec_agents.widgets.widget_write_refused_error import WidgetWriteRefusedError


def save_widget(
    policy: WidgetPolicy[WidgetT],
    request: HttpRequest,
    draft: WidgetDraft,
    widget: WidgetT | None = None,
) -> WidgetT:
    """Save `draft` as a new widget, or as the next version of `widget`, and return that row.

    `can_write` is asked of the result, and first of `widget` as stored. Saving a widget again
    replaces all of its content but not its mode, and leaves the `widget` passed in as it was.
    It evaluates no recipe, so check the recipe before, as the compiler does.

    Raises `InvalidWidgetError` for a broken rule: a live widget without a recipe, a snapshot
    with one, a value the recipe neither binds nor freezes, or a shared live widget with a
    frozen path. Raises `WidgetWriteRefusedError` when the policy refuses, which includes a
    shared snapshot unless `allows_shared_snapshot` says otherwise.
    """
    if not draft.title.strip():
        raise InvalidWidgetError("A widget needs a title.", field="title")
    if widget is None:
        saved = policy.new_widget(request)
    else:
        _require_write(policy, request, widget)
        saved = copy.copy(widget)
        saved.version = F("version") + 1
    _apply(saved, draft)
    user = getattr(request, "user", None)
    saved.saved_by = user if user is not None and user.is_authenticated else None
    _require_write(policy, request, saved)
    shared_snapshot = draft.mode == WidgetMode.SNAPSHOT and draft.scope == WidgetScope.SHARED
    if shared_snapshot and not policy.allows_shared_snapshot(request, saved):
        raise WidgetWriteRefusedError("A snapshot may not be shared here.")
    saved.save()
    saved.refresh_from_db(fields=["version"])
    return saved


def _require_write(policy: WidgetPolicy[WidgetT], request: HttpRequest, widget: WidgetT) -> None:
    if not policy.can_write(request, widget):
        raise WidgetWriteRefusedError("This caller may not save the widget.")


def _apply(widget: AbstractWidget, draft: WidgetDraft) -> None:
    """Copy `draft` onto `widget`, unsaved, as saved now."""
    widget.title = draft.title.strip()
    widget.scope = draft.scope
    widget.mode = draft.mode
    widget.operations = list(draft.operations)
    widget.catalog_id = _catalog_id(draft)
    widget.recipe = None if draft.recipe is None else dump_recipe(draft.recipe)
    widget.saved_at = timezone.now()


def _catalog_id(draft: WidgetDraft) -> str:
    """The surface's own, so the two cannot disagree; `save` refuses a draft with none."""
    created = (operation.get("createSurface") or {} for operation in draft.operations)
    return next((body["catalogId"] for body in created if body.get("catalogId")), "")


__all__ = ["save_widget"]
