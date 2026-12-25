from __future__ import annotations

from typing import Any
from unittest import mock

import pytest
from django.contrib.auth.models import AbstractBaseUser
from django.db import transaction
from django.http import HttpRequest

from django_spec_agents.skills import (
    InvalidSkillError,
    SkillDraft,
    SkillWriteRefusedError,
    create_skill,
    update_skill,
)
from tests.skills.conftest import request_as
from tests.skills.testapp.models import PersonalFirstPolicy, SharingPolicy, TenantSkill

DRAFT = SkillDraft(name="triage", description="Sort the inbox.", body="Read, then sort.")


@pytest.mark.parametrize("scope", [None, "shared", "personal"])
def test_a_create_goes_where_it_is_asked_and_by_default_where_new_skill_says(
    admin: AbstractBaseUser, scope: Any
) -> None:
    skill = create_skill(SharingPolicy(), request_as(admin), DRAFT, scope=scope)

    row = TenantSkill.objects.get(pk=skill.pk)
    assert (row.owner, row.created_by) == (admin if scope == "personal" else None, admin)


def test_a_create_in_a_scope_the_caller_may_not_write_is_refused(member: AbstractBaseUser) -> None:
    with pytest.raises(SkillWriteRefusedError):
        create_skill(SharingPolicy(), request_as(member), DRAFT, scope="shared")

    assert not TenantSkill.objects.exists()


class _LabelsOnly(PersonalFirstPolicy):
    def scope(self, request: HttpRequest, skill: TenantSkill) -> str:
        return "shared" if skill.owner_id is None else "personal"


@pytest.mark.parametrize(
    ("policy", "scope"),
    [(PersonalFirstPolicy(), "personal"), (_LabelsOnly(), "shared")],
    ids=["no-scope", "another-scope"],
)
def test_a_policy_that_cannot_place_refuses_a_scope_it_does_not_already_give(
    member: AbstractBaseUser, policy: Any, scope: Any
) -> None:
    with pytest.raises(InvalidSkillError, match="cannot be chosen here") as refused:
        create_skill(policy, request_as(member), DRAFT, scope=scope)

    assert refused.value.field == "scope"
    assert not TenantSkill.objects.exists()


def test_a_policy_that_only_labels_accepts_the_scope_it_gives(member: AbstractBaseUser) -> None:
    create_skill(_LabelsOnly(), request_as(member), DRAFT, scope="personal")

    assert TenantSkill.objects.get().owner == member


def test_a_create_in_a_scope_outside_the_two_is_refused(member: AbstractBaseUser) -> None:
    team: Any = "team"

    with pytest.raises(InvalidSkillError, match="personal or shared") as refused:
        create_skill(SharingPolicy(), request_as(member), DRAFT, scope=team)

    assert refused.value.field == "scope"


@pytest.mark.parametrize("answers", [[True], [False, True]], ids=["asked", "constraint-only"])
def test_a_create_or_a_rename_to_a_taken_name_is_refused(
    member: AbstractBaseUser, answers: list[bool]
) -> None:
    create_skill(SharingPolicy(), request_as(member), DRAFT)
    other = create_skill(SharingPolicy(), request_as(member), SkillDraft("other", "d", "b"))
    policy = mock.Mock(wraps=SharingPolicy())

    policy.name_taken.side_effect = answers
    with transaction.atomic(), pytest.raises(InvalidSkillError, match="already named") as created:
        create_skill(policy, request_as(member), DRAFT)
    policy.name_taken.side_effect = answers
    with transaction.atomic(), pytest.raises(InvalidSkillError, match="already named") as renamed:
        update_skill(policy, request_as(member), other, DRAFT)

    assert (created.value.field, renamed.value.field) == ("name", "name")
    assert sorted(TenantSkill.objects.values_list("name", flat=True)) == ["other", "triage"]


def test_a_name_is_asked_about_only_once_the_write_is_allowed(member: AbstractBaseUser) -> None:
    TenantSkill.objects.create(owner=None, name="triage", description="d", body="b")

    with pytest.raises(SkillWriteRefusedError):
        create_skill(SharingPolicy(), request_as(member), DRAFT, scope="shared")


def test_an_update_that_keeps_its_name_does_not_ask_whether_it_is_taken(
    member: AbstractBaseUser,
) -> None:
    skill = create_skill(SharingPolicy(), request_as(member), DRAFT)
    policy = mock.Mock(wraps=SharingPolicy())
    policy.name_taken.return_value = True

    update_skill(policy, request_as(member), skill, SkillDraft("triage", "New.", "New body."))

    policy.name_taken.assert_not_called()
    assert TenantSkill.objects.get().body == "New body."
