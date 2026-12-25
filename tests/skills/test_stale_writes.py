from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest
from django.contrib.auth.models import AbstractBaseUser
from django.db import connections, models
from django.utils.connection import ConnectionDoesNotExist

from django_spec_agents.skills import (
    MAX_VISIBLE_SKILLS,
    SkillDraft,
    SkillLimitError,
    SkillWriteRefusedError,
    change_skill_scope,
    create_skill,
    disable_skill,
    enable_skill,
    update_skill,
)
from tests.skills.conftest import request_as
from tests.skills.testapp.models import PersonalFirstPolicy, SharingPolicy, TenantSkill

DRAFT = SkillDraft(name="triage", description="Sort the inbox.", body="Read, then sort.")
CHANGED = SkillDraft("renamed", "Other.", "Other body.", False, False)

Write = Callable[[PersonalFirstPolicy, Any, TenantSkill], TenantSkill]

WRITES: list[Any] = [
    pytest.param(lambda *asked: update_skill(*asked, CHANGED), id="update"),
    pytest.param(disable_skill, id="disable"),
    pytest.param(enable_skill, id="enable"),
]


@pytest.mark.parametrize("write", WRITES)
def test_a_write_from_an_instance_read_before_a_move_does_not_undo_the_move(
    policy: PersonalFirstPolicy, admin: AbstractBaseUser, write: Write
) -> None:
    before = TenantSkill.objects.create(owner=admin, name="triage", description="d", body="b")
    TenantSkill.objects.update(owner=None)

    written = write(policy, request_as(admin), before)

    assert TenantSkill.objects.get().owner_id is None
    assert written.owner_id is None


@pytest.mark.parametrize("write", WRITES)
def test_a_write_to_a_deleted_skill_raises_and_inserts_nothing(
    policy: PersonalFirstPolicy, member: AbstractBaseUser, write: Write
) -> None:
    gone = create_skill(policy, request_as(member), DRAFT)
    TenantSkill.objects.all().delete()

    with pytest.raises(TenantSkill.DoesNotExist, match="The skill is gone"):
        write(policy, request_as(member), gone)

    assert not TenantSkill.objects.exists()


@pytest.mark.parametrize("write", WRITES)
def test_a_write_is_judged_on_the_stored_row_not_on_the_instance(
    policy: PersonalFirstPolicy, member: AbstractBaseUser, write: Write
) -> None:
    before = create_skill(policy, request_as(member), DRAFT)
    TenantSkill.objects.update(owner=None, name="secret-plan")

    with pytest.raises(SkillWriteRefusedError) as refused:
        write(policy, request_as(member), before)

    assert "secret-plan" not in str(refused.value)


def test_a_disable_keeps_the_text_written_since_the_instance_was_read(
    policy: PersonalFirstPolicy, member: AbstractBaseUser
) -> None:
    before = create_skill(policy, request_as(member), DRAFT)
    TenantSkill.objects.update(body="Newer body.")

    disable_skill(policy, request_as(member), before)

    row = TenantSkill.objects.get()
    assert (row.body, row.enabled) == ("Newer body.", False)


def test_an_update_or_a_disable_leaves_the_instance_it_was_given_as_it_was(
    policy: PersonalFirstPolicy, member: AbstractBaseUser
) -> None:
    given = create_skill(policy, request_as(member), DRAFT)

    updated = update_skill(policy, request_as(member), given, CHANGED)
    disabled = disable_skill(policy, request_as(member), given)

    assert (given.name, given.body, given.enabled) == ("triage", "Read, then sort.", True)
    assert (updated.name, updated.enabled) == ("renamed", True)
    assert (disabled.name, disabled.enabled) == ("renamed", False)


def test_an_enable_leaves_the_instance_it_was_given_as_it_was(
    policy: PersonalFirstPolicy, member: AbstractBaseUser
) -> None:
    given = disable_skill(
        policy, request_as(member), create_skill(policy, request_as(member), DRAFT)
    )

    enabled = enable_skill(policy, request_as(member), given)

    assert (given.enabled, enabled.enabled) == (False, True)


def test_an_enable_past_the_cap_leaves_the_row_off(
    policy: PersonalFirstPolicy, member: AbstractBaseUser
) -> None:
    off = TenantSkill.objects.create(
        owner=member, name="triage", description="d", body="b", enabled=False
    )
    TenantSkill.objects.bulk_create(
        TenantSkill(owner=member, name=f"s{index}", description="d", body="b")
        for index in range(MAX_VISIBLE_SKILLS)
    )

    with pytest.raises(SkillLimitError):
        enable_skill(policy, request_as(member), off)

    assert TenantSkill.objects.get(pk=off.pk).enabled is False


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("write", WRITES)
def test_a_write_locks_the_row_in_a_transaction(
    policy: PersonalFirstPolicy,
    member: AbstractBaseUser,
    write: Write,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    skill = create_skill(policy, request_as(member), DRAFT)
    locked: list[bool] = []
    select = models.QuerySet.select_for_update

    def watch(self: models.QuerySet, *args: Any, **kwargs: Any) -> models.QuerySet:
        locked.append(connections[self.db].in_atomic_block)
        return select(self, *args, **kwargs)

    monkeypatch.setattr(models.QuerySet, "select_for_update", watch)

    write(policy, request_as(member), skill)

    assert locked == [True]


class _Router:
    """Names `first` for the first write it is asked about and an unset database afterwards."""

    def __init__(self, first: str, reads: str = "default") -> None:
        self.answers = [first]
        self.reads = reads

    def db_for_read(self, model: type[models.Model], **hints: Any) -> str:
        return self.reads

    def db_for_write(self, model: type[models.Model], **hints: Any) -> str:
        return self.answers.pop() if self.answers else "asked-again"

    def allow_relation(self, *related: models.Model, **hints: Any) -> bool:
        return True


ROUTED: list[Any] = [
    *WRITES,
    pytest.param(lambda *asked: update_skill(*asked, DRAFT), id="update-same-name"),
    pytest.param(lambda *asked: change_skill_scope(*asked, "shared"), id="move"),
]


@pytest.mark.parametrize("write", ROUTED)
def test_the_whole_write_uses_the_database_the_router_names_not_the_one_read_from(
    admin: AbstractBaseUser, settings: Any, write: Write
) -> None:
    skill = create_skill(SharingPolicy(), request_as(admin), DRAFT, scope="personal")
    skill._state.db = "replica"
    settings.DATABASE_ROUTERS = [_Router("default")]

    written = write(SharingPolicy(), request_as(admin), skill)

    assert written._state.db == "default"


@pytest.mark.parametrize("write", ROUTED)
def test_a_write_goes_nowhere_but_the_database_the_router_names(
    admin: AbstractBaseUser, settings: Any, write: Write
) -> None:
    skill = create_skill(SharingPolicy(), request_as(admin), DRAFT, scope="personal")
    settings.DATABASE_ROUTERS = [_Router("primary")]

    with pytest.raises(ConnectionDoesNotExist, match="primary"):
        write(SharingPolicy(), request_as(admin), skill)


def test_the_row_is_not_read_from_the_read_database(
    policy: PersonalFirstPolicy, member: AbstractBaseUser, settings: Any
) -> None:
    skill = create_skill(policy, request_as(member), DRAFT)
    settings.DATABASE_ROUTERS = [_Router("default", reads="replica")]

    assert disable_skill(policy, request_as(member), skill).enabled is False


def test_a_create_goes_to_the_database_the_router_names(
    policy: PersonalFirstPolicy, member: AbstractBaseUser, settings: Any
) -> None:
    router = _Router("primary")
    router.answers *= 9  # assigning a relation asks too
    settings.DATABASE_ROUTERS = [router]

    with pytest.raises(ConnectionDoesNotExist, match="primary"):
        create_skill(policy, request_as(member), DRAFT)
