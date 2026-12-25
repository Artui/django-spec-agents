from __future__ import annotations

from django.http import HttpRequest

from django_spec_agents.skills.types.skill_draft import SkillDraft
from django_spec_agents.skills.types.skill_policy import SkillPolicy
from django_spec_agents.skills.types.skill_scope import SkillScope
from django_spec_agents.skills.types.skill_t import SkillT
from django_spec_agents.skills.utils import (
    apply_draft,
    clean_draft,
    place_skill,
    require_free_name,
    require_room,
    require_scope,
    require_unflagged,
    require_unreserved,
    require_write,
    save_named,
)
from django_spec_agents.utils import write_database


def create_skill(
    policy: SkillPolicy[SkillT],
    request: HttpRequest,
    draft: SkillDraft,
    *,
    scope: SkillScope | None = None,
) -> SkillT:
    """Create a skill from `draft`, if `can_write` admits it.

    It goes in the scope `policy.new_skill` gives, or in `scope`, which the policy's
    `SkillPlacing` hooks set. Without them any scope but the one it already has is refused.

    Raises `InvalidSkillError` for a broken rule, `SkillLimitError` when the caller already sees
    `MAX_VISIBLE_SKILLS` enabled skills, and `SkillWriteRefusedError` when the policy refuses.
    A name the policy reserves through `ReservedSkillNames` or says is taken through
    `SkillNaming`, a scope it cannot give, and a description or body its `SkillScanning`
    scanner flags, are an `InvalidSkillError`.
    """
    if scope is not None:
        require_scope(scope)
    cleaned = clean_draft(draft)
    require_unflagged(policy, cleaned)
    require_unreserved(policy, request, cleaned.name)
    require_room(policy, request)
    skill = policy.new_skill(request)
    apply_draft(skill, cleaned)
    user = getattr(request, "user", None)
    if user is not None and user.is_authenticated:
        skill.created_by = user
    if scope is not None:
        place_skill(policy, request, skill, scope)
    require_write(policy, request, skill)
    require_free_name(policy, request, skill)
    return save_named(policy, request, skill, write_database(skill))
