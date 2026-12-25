from __future__ import annotations

from django.db import transaction
from django.http import HttpRequest

from django_spec_agents.skills.types.skill_policy import SkillPolicy
from django_spec_agents.skills.types.skill_t import SkillT
from django_spec_agents.skills.utils import lock_skill, require_write
from django_spec_agents.utils import write_database


def disable_skill(policy: SkillPolicy[SkillT], request: HttpRequest, skill: SkillT) -> SkillT:
    """Turn `skill`'s row off if `can_write` admits it and the result, and return it.

    The `skill` passed in only names the row, which is read again under a lock, and is left as
    it was. Raises `SkillWriteRefusedError` when the policy refuses, and the model's
    `DoesNotExist` when the row is gone.
    """
    using = write_database(skill)
    with transaction.atomic(using=using):
        stored = lock_skill(skill, using)
        require_write(policy, request, stored)
        stored.enabled = False
        require_write(policy, request, stored)
        stored.save(using=using)
        return stored
