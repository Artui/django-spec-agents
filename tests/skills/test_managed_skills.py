from __future__ import annotations

import subprocess
import sys
from dataclasses import FrozenInstanceError
from pathlib import Path

import pytest
from django.contrib.auth.models import AbstractBaseUser
from django.http import HttpRequest
from django.utils.translation import gettext_lazy, override

from django_spec_agents import Managed, who_manages
from django_spec_agents.skills import (
    SkillDraft,
    SkillManaging,
    SkillWriteRefusedError,
    create_skill,
    disable_skill,
    update_skill,
)
from tests.skills.conftest import request_as
from tests.skills.testapp.models import PersonalFirstPolicy, TenantSkill

_ROOT = Path(__file__).resolve().parents[2]
DRAFT = SkillDraft(name="triage", description="Sort.", body="Sort.")
EDITED = SkillDraft(name="triage", description="Sort.", body="Sort by date.")

_POLICIES = """\
from __future__ import annotations

from django.http import HttpRequest

from django_spec_agents import Managed
from django_spec_agents.skills import SkillManaging, SkillPolicy
from tests.skills.testapp.models import PersonalFirstPolicy, TenantSkill


class Managing(PersonalFirstPolicy):
    def managed(self, request: HttpRequest, row: TenantSkill) -> Managed | None:
        return None


skills: SkillPolicy[TenantSkill] = Managing()
managing: SkillManaging[TenantSkill] = Managing()
"""


class _ManagedPolicy(PersonalFirstPolicy):
    """Company skills are managed by Northwind, which its staff are not told."""

    def managed(self, request: HttpRequest, row: TenantSkill) -> Managed | None:
        if row.owner_id is not None or request.user.is_staff:
            return None
        return Managed(by="Northwind")


class _ManagesAll(PersonalFirstPolicy):
    def managed(self, request: HttpRequest, row: TenantSkill) -> Managed | None:
        return Managed(by="Northwind")


class _TurnedOff(_ManagesAll):
    managed = None


class _Translated(PersonalFirstPolicy):
    def managed(self, request: HttpRequest, row: TenantSkill) -> Managed | None:
        return Managed(by=gettext_lazy("Monday"))


def _ty(tmp_path: Path, source: str) -> subprocess.CompletedProcess[str]:
    path = tmp_path / "policies.py"
    path.write_text(source)
    command = [sys.executable, "-m", "ty", "check", "--no-progress", str(path)]
    return subprocess.run(command, cwd=_ROOT, capture_output=True, text=True, check=False)


def test_the_hook_answers_who_manages_a_skill_for_this_caller(
    member: AbstractBaseUser, admin: AbstractBaseUser
) -> None:
    policy = _ManagedPolicy()
    company = create_skill(policy, request_as(admin), DRAFT)
    own = create_skill(policy, request_as(member), DRAFT)

    assert who_manages(policy, request_as(member), company) == Managed(by="Northwind")
    assert who_manages(policy, request_as(member), own) is None
    assert who_manages(policy, request_as(admin), company) is None


@pytest.mark.parametrize("policy", [PersonalFirstPolicy(), _TurnedOff()])
def test_a_skill_policy_without_the_hook_has_ordinary_rows(
    policy: PersonalFirstPolicy, admin: AbstractBaseUser
) -> None:
    company = create_skill(policy, request_as(admin), DRAFT)

    assert who_manages(policy, request_as(admin), company) is None


def test_a_translated_name_is_read_in_the_callers_language(admin: AbstractBaseUser) -> None:
    with override("de"):
        answer = who_manages(_Translated(), request_as(admin), TenantSkill())

    assert answer is not None
    assert type(answer.by) is str
    assert answer.by == "Montag"


def test_a_managed_skill_is_edited_and_turned_off_by_whoever_can_write_it(
    admin: AbstractBaseUser,
) -> None:
    policy, request = _ManagesAll(), request_as(admin)
    skill = create_skill(policy, request, DRAFT)

    update_skill(policy, request, skill, EDITED)
    disable_skill(policy, request, skill)

    stored = TenantSkill.objects.get(pk=skill.pk)
    assert (stored.body, stored.enabled) == ("Sort by date.", False)


def test_an_unmanaged_skill_is_still_refused_where_can_write_says_no(
    member: AbstractBaseUser, admin: AbstractBaseUser
) -> None:
    policy = PersonalFirstPolicy()
    company = create_skill(policy, request_as(admin), DRAFT)

    assert who_manages(policy, request_as(member), company) is None
    with pytest.raises(SkillWriteRefusedError):
        update_skill(policy, request_as(member), company, EDITED)


def test_a_skill_policy_opts_in_by_defining_managed() -> None:
    assert isinstance(_ManagedPolicy(), SkillManaging)
    assert not isinstance(PersonalFirstPolicy(), SkillManaging)


def test_ty_reads_the_hook_off_skill_managing(tmp_path: Path) -> None:
    passing = _ty(tmp_path, _POLICIES)
    assert passing.returncode == 0, passing.stdout + passing.stderr

    without = "missing: SkillManaging[TenantSkill] = PersonalFirstPolicy()\n"
    refused = _ty(tmp_path, _POLICIES + without)
    assert refused.returncode == 1
    assert "missing: SkillManaging" in refused.stdout


def test_the_answer_cannot_be_changed() -> None:
    with pytest.raises(FrozenInstanceError):
        Managed(by="Northwind").by = "Contoso"  # ty: ignore[invalid-assignment]
