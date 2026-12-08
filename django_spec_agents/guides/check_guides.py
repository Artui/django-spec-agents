from __future__ import annotations

from collections.abc import Collection, Iterable

from django.core.checks import CheckMessage, Error

from django_spec_agents.guides.types.default_guide_budget import DEFAULT_GUIDE_BUDGET
from django_spec_agents.guides.types.guide import Guide
from django_spec_agents.guides.utils import render_guide
from django_spec_agents.skills.types.create_skill_name import CREATE_SKILL_NAME

_UNKNOWN_TOOL = "django_spec_agents.E004"
_RESERVED_NAME = "django_spec_agents.E005"
_OVER_BUDGET = "django_spec_agents.E006"


def check_guides(
    guides: Iterable[Guide],
    *,
    tool_names: Collection[str],
    reserved_names: Collection[str] = (),
    budget: int = DEFAULT_GUIDE_BUDGET,
) -> list[CheckMessage]:
    """The Django check `Error`s for a host's guides: not auto-registered, the host registers it.

    `django_spec_agents.E004`: a guide names a tool missing from `tool_names`, which is every
    name the host's registry, specs and declared client tools provide. `django_spec_agents.E005`:
    a guide's name is in `reserved_names` (the code-registered skills) or is the bundled
    `create-skill`. `django_spec_agents.E006`: an auto-load guide's rendered text is over
    `budget`, so it can never auto-load.
    """
    available = set(tool_names)
    reserved = {CREATE_SKILL_NAME, *reserved_names}
    errors: list[CheckMessage] = []
    for guide in guides:
        missing = [name for name in guide.tools if name not in available]
        if missing:
            errors.append(
                Error(
                    f"Guide {guide.name!r} names tools the host does not provide: "
                    f"{', '.join(missing)}.",
                    hint="Name a registry, spec or declared client tool, exactly.",
                    id=_UNKNOWN_TOOL,
                )
            )
        if guide.name in reserved:
            errors.append(
                Error(
                    f"Guide {guide.name!r} has the name of a code-registered or bundled skill.",
                    hint="Rename the guide; two capabilities of one id cannot share a run.",
                    id=_RESERVED_NAME,
                )
            )
        size = len(render_guide(guide))
        if guide.auto_load and size > budget:
            errors.append(
                Error(
                    f"Guide {guide.name!r} is {size} characters, over the {budget} budget, "
                    "so it never auto-loads.",
                    hint="Shorten the body, raise the budget, or stop auto-loading it.",
                    id=_OVER_BUDGET,
                )
            )
    return errors
