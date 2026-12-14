from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from django_spec_agents.widgets.actions.types.action_binding import ActionBinding
from django_spec_agents.widgets.recipe.types.recipe import Recipe
from django_spec_agents.widgets.types.widget_mode import WidgetMode
from django_spec_agents.widgets.types.widget_scope import WidgetScope


@dataclass(frozen=True, kw_only=True)
class WidgetDraft:
    """What a person saves: the A2UI operations that draw one surface, and how to keep it.

    A live widget needs the `recipe` its data refreshes through; a snapshot takes none.
    `actions` says which tool each of its buttons calls, by the name the button sends. A button
    with none does nothing, and a snapshot takes none.
    """

    title: str
    scope: WidgetScope
    mode: WidgetMode
    operations: Sequence[dict[str, Any]]
    recipe: Recipe | None = None
    actions: Mapping[str, ActionBinding] = field(default_factory=dict)


__all__ = ["WidgetDraft"]
