from __future__ import annotations

from dataclasses import KW_ONLY, dataclass
from typing import Any

from django_spec_agents.types.managed_link import ManagedLink


@dataclass(frozen=True)
class Managed:
    """Who manages a skill or a widget, as a policy's optional `managed` hook answers it.

    `by` is shown to people as "Managed by Northwind", so it names a company or a team. It is a
    label and no lock: the policy's `can_write` decides every edit.

    `reason` is a sentence or two of plain text, on why or on how to have the row changed. `link`
    says where to read more. `custom` holds your own keys for your page, as JSON values: whoever
    sees the row can read them, and nothing here does.
    """

    by: str
    _: KW_ONLY
    reason: str | None = None
    link: ManagedLink | None = None
    custom: dict[str, Any] | None = None


__all__ = ["Managed"]
