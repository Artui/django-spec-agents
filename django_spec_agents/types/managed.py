from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Managed:
    """Who manages a skill or a widget, as a policy's optional `managed` hook answers it.

    `by` is shown to people as "Managed by Northwind", so it names a company or a team. It is a
    label and no lock: the policy's `can_write` decides every edit.
    """

    by: str


__all__ = ["Managed"]
