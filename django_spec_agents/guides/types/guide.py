from __future__ import annotations

from dataclasses import dataclass

from django_spec_agents.guides.invalid_guide_error import InvalidGuideError


@dataclass(frozen=True)
class Guide:
    """Operator instructions for one task, offered to the model as a deferred capability.

    `routes` are route ids, where `*` stands for one whole dot-segment: a guide with none is
    offered on every route and never auto-loads. `tools` are exact tool names, all of which the
    run must have for the guide to be offered. `auto_load` puts a guide whose route matches
    into the run's instructions, within the budget. `metadata` holds a `SKILL.md`'s host keys,
    those outside `django-spec-agents.*`, as `(key, value)` pairs in file order, for a host's
    `visible` to read: `dict(guide.metadata)`. A body is an instruction, never a grant.

    Raises:
        InvalidGuideError: `auto_load` without `routes`, or a `*` that is not a whole segment.
    """

    name: str
    description: str
    body: str
    routes: tuple[str, ...] = ()
    tools: tuple[str, ...] = ()
    auto_load: bool = False
    metadata: tuple[tuple[str, str], ...] = ()

    def __post_init__(self) -> None:
        if self.auto_load and not self.routes:
            raise InvalidGuideError(f"Guide {self.name!r} auto-loads but names no route.")
        for route in self.routes:
            if any(not part or ("*" in part and part != "*") for part in route.split(".")):
                raise InvalidGuideError(
                    f"Guide {self.name!r} route {route!r}: segments are non-empty and a `*` "
                    "stands for one whole dot-segment."
                )
