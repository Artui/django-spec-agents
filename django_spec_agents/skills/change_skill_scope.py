from __future__ import annotations

import copy

from django.db import transaction
from django.http import HttpRequest

from django_spec_agents.skills.types.skill_draft import SkillDraft
from django_spec_agents.skills.types.skill_policy import SkillPolicy
from django_spec_agents.skills.types.skill_scope import SkillScope
from django_spec_agents.skills.types.skill_t import SkillT
from django_spec_agents.skills.utils import (
    in_scope,
    lock_skill,
    place_skill,
    require_free_name,
    require_scope,
    require_unflagged,
    require_unreserved,
    require_write,
    save_named,
)
from django_spec_agents.utils import write_database


def change_skill_scope(
    policy: SkillPolicy[SkillT], request: HttpRequest, skill: SkillT, scope: SkillScope
) -> SkillT:
    """Share `skill` or take it back, through the policy's `SkillPlacing`, and return that row.

    The row keeps its id, text, flags, `enabled` and `created_by`. The `skill` passed in only
    names the row, which is read again under a lock, and is left as it was. The scope it
    already has changes nothing and answers the row, after `can_write` of it.

    To share, `can_write` is asked of the stored row and of the result, and the reserved names
    and the scanner as for a create. To take it back, `can_write` is asked of the stored row
    alone, since the result may be somebody else's, and neither of those two is, since they
    would keep the skill in the wider scope. Both ask the policy's `SkillNaming`.

    Raises `SkillWriteRefusedError` when `can_write` refuses, the model's `DoesNotExist` when
    the row is gone, and `InvalidSkillError` with field `scope` when the policy cannot place a
    skill or refuses to, `name` for a taken or reserved name, and `description` or `body` for a
    text the scanner flags.
    """
    require_scope(scope)
    using = write_database(skill)
    with transaction.atomic(using=using):
        stored = lock_skill(skill, using)
        require_write(policy, request, stored)
        if in_scope(policy, request, stored, scope):
            return stored
        moved = copy.copy(stored)
        place_skill(policy, request, moved, scope)
        if scope == "shared":
            require_write(policy, request, moved)
            require_unreserved(policy, request, moved.name)
        require_free_name(policy, request, moved)
        if scope == "shared":
            require_unflagged(policy, SkillDraft(moved.name, moved.description, moved.body))
        return save_named(policy, request, moved, using)


__all__ = ["change_skill_scope"]
