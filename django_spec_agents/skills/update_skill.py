from __future__ import annotations

from django.db import transaction
from django.http import HttpRequest

from django_spec_agents.skills.types.skill_draft import SkillDraft
from django_spec_agents.skills.types.skill_policy import SkillPolicy
from django_spec_agents.skills.types.skill_t import SkillT
from django_spec_agents.skills.utils import (
    apply_draft,
    clean_draft,
    lock_skill,
    require_free_name,
    require_unflagged,
    require_unreserved,
    require_write,
    save_named,
)
from django_spec_agents.utils import write_database


def update_skill(
    policy: SkillPolicy[SkillT], request: HttpRequest, skill: SkillT, draft: SkillDraft
) -> SkillT:
    """Replace the name, description, body and flags of `skill`'s row with `draft`'s; return it.

    The `skill` passed in only names the row, which is read again under a lock, and is left as
    it was. `can_write` is asked twice, of the row as stored and of the result, so a policy can
    refuse both touching a skill and a change to it.

    Raises `InvalidSkillError` for a broken rule, `SkillWriteRefusedError` when the policy
    refuses, and the model's `DoesNotExist` when the row is gone. A rename to a name the policy
    reserves through `ReservedSkillNames`, or says is taken through `SkillNaming`, is an
    `InvalidSkillError`; a skill that keeps its name is asked neither. So is a description or
    body the policy's `SkillScanning` scanner flags; the stored row is not scanned.
    """
    cleaned = clean_draft(draft)
    require_unflagged(policy, cleaned)
    using = write_database(skill)
    with transaction.atomic(using=using):
        stored = lock_skill(skill, using)
        renamed = cleaned.name != stored.name
        if renamed:
            require_unreserved(policy, request, cleaned.name)
        require_write(policy, request, stored)
        apply_draft(stored, cleaned)
        require_write(policy, request, stored)
        if renamed:
            require_free_name(policy, request, stored)
            return save_named(policy, request, stored, using)
        stored.save(using=using)
        return stored
