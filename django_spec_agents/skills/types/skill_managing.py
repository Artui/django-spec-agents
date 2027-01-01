from __future__ import annotations

from typing import Generic, Protocol, runtime_checkable

from django.http import HttpRequest

from django_spec_agents.skills.types.skill_policy import SkillT
from django_spec_agents.types.managed import Managed


@runtime_checkable
class SkillManaging(Protocol, Generic[SkillT]):
    """The optional hook a [`SkillPolicy`][django_spec_agents.skills.SkillPolicy] adds to say
    who manages a skill, for a transport to label it with.

    It locks nothing: ``can_write`` decides every edit, whatever this answers, and nothing in this
    package asks it. Read it through [`who_manages`][django_spec_agents.who_manages], which takes
    a policy without the method, or where it is ``None``, to manage no row. It is sync: an async
    one manages no row either, and an error is logged.
    """

    def managed(self, request: HttpRequest, row: SkillT) -> Managed | None:
        """Who manages `row`, or ``None`` for an ordinary skill."""
        ...


__all__ = ["SkillManaging"]
