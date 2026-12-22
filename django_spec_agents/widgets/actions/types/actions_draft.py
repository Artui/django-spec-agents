from __future__ import annotations

from pydantic.dataclasses import dataclass

from django_spec_agents.widgets.actions.types.drafted_action import DraftedAction


@dataclass(frozen=True, kw_only=True)
class ActionsDraft:
    """What the model writes; a button it leaves out stays unbound."""

    actions: list[DraftedAction]


__all__ = ["ActionsDraft", "DraftedAction"]
