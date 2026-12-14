from __future__ import annotations

from dataclasses import dataclass, field

from django_spec_agents.widgets.actions.types.action_binding import ActionBinding
from django_spec_agents.widgets.actions.types.bind_status import BindStatus


@dataclass(frozen=True, kw_only=True)
class BoundActions:
    """What `bind_actions` gave: the bindings to store, by action name, and what they cost.

    `unbound` names the surface's other actions, which do nothing in the saved widget.
    """

    actions: dict[str, ActionBinding] = field(default_factory=dict)
    unbound: list[str] = field(default_factory=list)
    status: BindStatus
    model: str
    input_tokens: int = 0
    output_tokens: int = 0


__all__ = ["BoundActions"]
