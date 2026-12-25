from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest import mock

import pytest
from django.contrib.auth.models import AbstractBaseUser
from django.db import IntegrityError, connection, connections, models, transaction
from django.http import HttpRequest

from django_spec_agents.skills import (
    InvalidSkillError,
    SkillNaming,
    SkillPlacing,
    SkillWriteRefusedError,
    change_skill_scope,
)
from tests.skills.conftest import request_as
from tests.skills.testapp.models import PersonalFirstPolicy, SharingPolicy, TenantSkill

KEPT = (
    "id",
    "name",
    "description",
    "body",
    "user_invocable",
    "model_invocable",
    "enabled",
    "created_by_id",
    "created_at",
)


class _Flagging:
    def scan(self, content: str, *, source: str = "") -> Any:
        return SimpleNamespace(flagged="secret" in content, summary=lambda: "a threat")


class _Strict(SharingPolicy):
    """Reserves `standup` and flags any text with `secret` in it."""

    scanner = _Flagging()

    def reserved_names(self, request: HttpRequest) -> set[str]:
        return {"standup"}


def _stored(
    owner: AbstractBaseUser | None, made_by: AbstractBaseUser | None, **fields: Any
) -> TenantSkill:
    text = {"name": "triage", "description": "Sort.", "body": "Read, then sort.", **fields}
    return TenantSkill.objects.create(owner=owner, created_by=made_by, **text)


def _kept(skill: TenantSkill) -> dict[str, Any]:
    return {name: getattr(skill, name) for name in KEPT}


@pytest.mark.parametrize("scope", ["shared", "personal"])
def test_a_move_changes_the_scope_and_keeps_everything_else(
    admin: AbstractBaseUser, scope: Any
) -> None:
    owner = admin if scope == "shared" else None
    given = _stored(owner, admin, user_invocable=False, model_invocable=False, enabled=False)

    moved = change_skill_scope(SharingPolicy(), request_as(admin), given, scope)

    row = TenantSkill.objects.get()
    assert row.owner == (None if scope == "shared" else admin)
    assert _kept(row) == _kept(given) == _kept(moved)
    assert row.updated_at > given.updated_at
    assert (moved.owner_id, given.owner_id) == (row.owner_id, None if owner is None else admin.pk)


def test_a_skill_somebody_else_made_goes_back_to_them(
    member: AbstractBaseUser, admin: AbstractBaseUser
) -> None:
    company = _stored(None, member)

    change_skill_scope(SharingPolicy(), request_as(admin), company, "personal")

    row = TenantSkill.objects.get()
    assert (row.owner, row.created_by) == (member, member)
    assert not SharingPolicy().can_write(request_as(admin), row)


@pytest.mark.parametrize("gone", ["deleted", "deactivated"])
def test_a_skill_whose_maker_is_gone_is_not_taken_back(
    member: AbstractBaseUser, admin: AbstractBaseUser, gone: str
) -> None:
    company = _stored(None, member)
    if gone == "deleted":
        member.delete()
    else:
        type(member).objects.filter(pk=member.pk).update(is_active=False)

    with pytest.raises(InvalidSkillError, match="Nobody would see") as refused:
        change_skill_scope(SharingPolicy(), request_as(admin), company, "personal")

    assert refused.value.field == "scope"
    assert TenantSkill.objects.get().owner is None


def test_the_stored_row_must_be_the_callers_to_write_before_anything_else_is_asked(
    member: AbstractBaseUser,
) -> None:
    company = _stored(None, None)
    policy = mock.Mock(wraps=SharingPolicy())

    with pytest.raises(SkillWriteRefusedError):
        change_skill_scope(policy, request_as(member), company, "shared")

    policy.scope.assert_not_called()
    policy.place.assert_not_called()


def test_sharing_asks_can_write_of_the_result(member: AbstractBaseUser) -> None:
    own = _stored(member, member)

    with pytest.raises(SkillWriteRefusedError):
        change_skill_scope(SharingPolicy(), request_as(member), own, "shared")

    assert TenantSkill.objects.get().owner == member


@pytest.mark.parametrize("scope", ["shared", "personal"])
def test_the_scope_a_skill_already_has_changes_nothing(admin: AbstractBaseUser, scope: Any) -> None:
    skill = _stored(None if scope == "shared" else admin, None)
    policy = mock.Mock(wraps=SharingPolicy())

    answered = change_skill_scope(policy, request_as(admin), skill, scope)

    assert (answered.pk, answered.updated_at) == (skill.pk, skill.updated_at)
    assert TenantSkill.objects.get().updated_at == skill.updated_at
    policy.place.assert_not_called()


@pytest.mark.parametrize(
    ("fields", "field"),
    [
        ({"name": "standup"}, "name"),
        ({"description": "A secret."}, "description"),
        ({"body": "A secret."}, "body"),
    ],
    ids=["reserved", "flagged-description", "flagged-body"],
)
def test_reserved_names_and_the_scanner_are_asked_to_share_but_not_to_take_back(
    admin: AbstractBaseUser, fields: dict[str, str], field: str
) -> None:
    skill = _stored(admin, admin, **fields)

    with pytest.raises(InvalidSkillError) as refused:
        change_skill_scope(_Strict(), request_as(admin), skill, "shared")
    assert refused.value.field == field
    assert TenantSkill.objects.get().owner == admin

    TenantSkill.objects.update(owner=None)
    change_skill_scope(_Strict(), request_as(admin), skill, "personal")
    assert TenantSkill.objects.get().owner == admin


@pytest.mark.parametrize("scope", ["shared", "personal"])
def test_a_name_taken_in_the_target_scope_is_refused(admin: AbstractBaseUser, scope: Any) -> None:
    personal, company = _stored(admin, admin), _stored(None, admin)
    moving = personal if scope == "shared" else company

    with pytest.raises(InvalidSkillError, match="already named 'triage'") as refused:
        change_skill_scope(SharingPolicy(), request_as(admin), moving, scope)

    assert refused.value.field == "name"
    assert TenantSkill.objects.filter(owner=None).count() == 1


def test_a_taken_name_is_answered_before_the_scanner(admin: AbstractBaseUser) -> None:
    _stored(None, admin)
    flagged = _stored(admin, admin, body="A secret.")

    with pytest.raises(InvalidSkillError) as refused:
        change_skill_scope(_Strict(), request_as(admin), flagged, "shared")

    assert refused.value.field == "name"


def test_a_name_only_the_constraint_catches_is_refused_too(admin: AbstractBaseUser) -> None:
    _stored(None, admin)
    personal = _stored(admin, admin)
    policy = mock.Mock(wraps=SharingPolicy())
    policy.name_taken.side_effect = [False, True]

    with transaction.atomic(), pytest.raises(InvalidSkillError) as refused:
        change_skill_scope(policy, request_as(admin), personal, "shared")

    assert refused.value.field == "name"
    assert TenantSkill.objects.get(pk=personal.pk).owner == admin


def test_the_save_has_a_savepoint_of_its_own(
    admin: AbstractBaseUser, monkeypatch: pytest.MonkeyPatch
) -> None:
    depths: list[int] = []
    save = TenantSkill.save

    def watched(self: TenantSkill, **kwargs: Any) -> None:
        depths.append(len(connection.savepoint_ids))
        save(self, **kwargs)

    policy = mock.Mock(wraps=SharingPolicy())
    policy.name_taken.side_effect = lambda *asked: depths.append(len(connection.savepoint_ids))
    personal = _stored(admin, admin)
    monkeypatch.setattr(TenantSkill, "save", watched)

    change_skill_scope(policy, request_as(admin), personal, "shared")

    asked, saved = depths
    assert saved == asked + 1


@pytest.mark.parametrize("asked", [True, False], ids=["says-free", "cannot-say"])
def test_a_constraint_that_is_not_about_the_name_is_raised_as_it_is(
    admin: AbstractBaseUser, asked: bool
) -> None:
    _stored(None, admin)
    personal = _stored(admin, admin)
    policy = mock.Mock(wraps=SharingPolicy())
    if asked:
        policy.name_taken.side_effect = [False, False]
    else:
        policy.name_taken = None

    with pytest.raises(IntegrityError):
        change_skill_scope(policy, request_as(admin), personal, "shared")


def test_a_move_from_an_instance_read_before_an_edit_keeps_the_edit(
    admin: AbstractBaseUser,
) -> None:
    before = _stored(admin, admin)
    TenantSkill.objects.update(body="Newer body.")

    change_skill_scope(SharingPolicy(), request_as(admin), before, "shared")

    assert TenantSkill.objects.get().body == "Newer body."


def test_a_move_of_a_deleted_skill_raises_and_inserts_nothing(admin: AbstractBaseUser) -> None:
    gone = _stored(admin, admin)
    TenantSkill.objects.all().delete()

    with pytest.raises(TenantSkill.DoesNotExist, match="The skill is gone"):
        change_skill_scope(SharingPolicy(), request_as(admin), gone, "shared")

    assert not TenantSkill.objects.exists()


@pytest.mark.django_db(transaction=True)
def test_a_move_locks_the_row_in_a_transaction(
    admin: AbstractBaseUser, monkeypatch: pytest.MonkeyPatch
) -> None:
    skill = _stored(admin, admin)
    locked: list[bool] = []
    select = models.QuerySet.select_for_update

    def watch(self: models.QuerySet, *args: Any, **kwargs: Any) -> models.QuerySet:
        locked.append(connections[self.db].in_atomic_block)
        return select(self, *args, **kwargs)

    monkeypatch.setattr(models.QuerySet, "select_for_update", watch)

    change_skill_scope(SharingPolicy(), request_as(admin), skill, "shared")

    assert locked == [True]


def test_a_scope_outside_the_two_is_refused(admin: AbstractBaseUser) -> None:
    team: Any = "team"

    with pytest.raises(InvalidSkillError, match="personal or shared") as refused:
        change_skill_scope(SharingPolicy(), request_as(admin), _stored(admin, admin), team)

    assert refused.value.field == "scope"


@pytest.mark.parametrize("missing", ["place", "scope"])
def test_a_policy_with_either_hook_none_cannot_move_a_skill(
    admin: AbstractBaseUser, missing: str
) -> None:
    policy = SharingPolicy()
    setattr(policy, missing, None)

    with pytest.raises(InvalidSkillError, match="cannot be chosen here") as refused:
        change_skill_scope(policy, request_as(admin), _stored(admin, admin), "shared")

    assert refused.value.field == "scope"
    assert TenantSkill.objects.get().owner == admin


def test_a_policy_opts_in_by_defining_the_hooks() -> None:
    assert isinstance(SharingPolicy(), SkillPlacing) and isinstance(SharingPolicy(), SkillNaming)
    assert not isinstance(PersonalFirstPolicy(), SkillPlacing | SkillNaming)
