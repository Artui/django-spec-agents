from __future__ import annotations

from typing import Generic, Protocol, runtime_checkable

from django.http import HttpRequest

from django_spec_agents.skills.types.skill_policy import SkillT
from django_spec_agents.skills.types.skill_scope import SkillScope
from django_spec_agents.skills.types.skill_scoping import SkillScoping


@runtime_checkable
class SkillPlacing(SkillScoping[SkillT], Protocol, Generic[SkillT]):
    """The optional hooks a [`SkillPolicy`][django_spec_agents.skills.SkillPolicy] adds to put a
    skill in the scope a caller asks for.

    A policy that defines ``scope`` and ``place`` has ``change_skill_scope`` share a stored
    skill and take it back, and ``create_skill`` accept a ``scope``. The scope is held in the
    host's own columns, so only the host can set them. A policy without either method, or
    where one is ``None``, moves nothing.

    With ``place``, ``scope`` says where the row is, whoever asks. One that calls a colleague's
    personal skill ``"shared"`` makes sharing that skill do nothing.

    Both are sync. An async one is never awaited: an error is logged, and the write is refused
    with an ``InvalidSkillError`` with field ``scope``.
    """

    def place(self, request: HttpRequest, skill: SkillT, scope: SkillScope) -> None:
        """Set the columns that put `skill`, a copy nothing has saved, in `scope`.

        Raise ``InvalidSkillError`` with field ``scope`` to refuse, for example when nobody
        would see the result.
        """
        ...


__all__ = ["SkillPlacing"]
