from __future__ import annotations

from typing import Any

import pytest
from asgiref.sync import async_to_sync
from django.contrib.auth.models import AbstractBaseUser

from django_spec_agents.skills import build_skill_tools
from tests.skills.conftest import request_as
from tests.skills.testapp.models import PersonalFirstPolicy, TenantSkill

# The tools write through `sync_to_async`.
pytestmark = pytest.mark.django_db(transaction=True)


class _AsyncWrite(PersonalFirstPolicy):
    async def can_write(self, request: Any, skill: TenantSkill) -> bool:
        return True


def _call(user: AbstractBaseUser, tool_name: str, /, **args: Any) -> Any:
    toolset = build_skill_tools(_AsyncWrite(), request_as(user))
    return async_to_sync(toolset.tools[tool_name].function)(**args)


def _skill(user: AbstractBaseUser) -> TenantSkill:
    return TenantSkill.objects.create(
        owner=user, name="triage", description="Sort.", body="Sort them."
    )


def _never_awaited(recwarn: pytest.WarningsRecorder) -> list[str]:
    return [str(w.message) for w in recwarn if "never awaited" in str(w.message)]


def test_an_awaitable_can_write_lists_a_skill_as_not_writable(
    member: AbstractBaseUser, recwarn: pytest.WarningsRecorder
) -> None:
    _skill(member)

    [listed] = _call(member, "list_skills")

    assert listed["writable"] is False
    assert _never_awaited(recwarn) == []


def test_an_awaitable_can_write_admits_no_write(
    member: AbstractBaseUser, recwarn: pytest.WarningsRecorder
) -> None:
    _skill(member)

    answer = _call(member, "update_skill", name="triage", description="Sort.", body="Changed.")

    assert answer == "This skill may not be written by this caller."
    assert TenantSkill.objects.get().body == "Sort them."
    assert _never_awaited(recwarn) == []
