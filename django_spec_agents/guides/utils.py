from __future__ import annotations

from collections.abc import Iterable

from django_spec_agents.guides.invalid_guide_error import InvalidGuideError
from django_spec_agents.guides.types.guide import Guide


def render_guide(guide: Guide) -> str:
    """A guide's text as the model reads it, which the budget measures."""
    return f"# Guide: {guide.name}\n\n{guide.body}"


def route_matches(pattern: str, route: str) -> bool:
    """Whether `route` matches `pattern` segment by segment, `*` standing for any one segment."""
    wanted, actual = pattern.split("."), route.split(".")
    return len(wanted) == len(actual) and all(
        w in ("*", a) for w, a in zip(wanted, actual, strict=True)
    )


def require_unique_names(guides: Iterable[Guide]) -> tuple[Guide, ...]:
    """`guides` as a tuple; raises `InvalidGuideError` when two share a name."""
    collected = tuple(guides)
    seen: set[str] = set()
    for guide in collected:
        if guide.name in seen:
            raise InvalidGuideError(f"Two guides are named {guide.name!r}.")
        seen.add(guide.name)
    return collected
