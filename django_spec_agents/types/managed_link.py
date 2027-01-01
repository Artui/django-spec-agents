from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ManagedLink:
    """Where to read more about a managed skill or widget, as `Managed.link`.

    `url` is absolute, `http` or `https`. [`who_manages`][django_spec_agents.who_manages] checks
    it and leaves out a link of another form, so building one here checks nothing.
    """

    url: str
    label: str


__all__ = ["ManagedLink"]
