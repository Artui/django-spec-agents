from __future__ import annotations

from typing import Generic, Protocol, runtime_checkable

from django.http import HttpRequest

from django_spec_agents.skills.types.skill_policy import SkillT


@runtime_checkable
class SkillNaming(Protocol, Generic[SkillT]):
    """The optional hook a [`SkillPolicy`][django_spec_agents.skills.SkillPolicy] adds to say
    that a name is taken, so that the caller is told so.

    A policy that defines ``name_taken`` is asked by a create, a rename and a change of scope,
    after ``can_write``, and a taken name is an ``InvalidSkillError`` with field ``name``. A
    policy without it, or where it is ``None``, is not asked.

    It is sync. An async one is never awaited: an error is logged, and each of those writes is
    refused with that same error, since nothing said that the name is free.
    """

    def name_taken(self, request: HttpRequest, skill: SkillT) -> bool:
        """Whether a row other than `skill` holds its name in the scope `skill` is in."""
        ...


__all__ = ["SkillNaming"]
