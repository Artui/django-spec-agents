from __future__ import annotations

import contextlib
from typing import Any

import pytest
from asgiref.sync import async_to_sync, sync_to_async
from django.contrib.auth.models import AbstractBaseUser
from django.db import transaction
from pydantic_ai import ModelRetry
from pydantic_ai.toolsets.function import FunctionToolset

from django_spec_agents.policy.guard.tool_guard import ToolGuard
from django_spec_agents.policy.guard.types.tool_guard_config import ToolGuardConfig
from django_spec_agents.registry.tool_registry import ToolRegistry
from django_spec_agents.skills import MAX_VISIBLE_SKILLS, build_skill_tools
from tests.skills.conftest import request_as
from tests.skills.testapp.models import PersonalFirstPolicy, SharingPolicy, TenantSkill

pytestmark = pytest.mark.django_db(transaction=True)


def _tools(user: AbstractBaseUser) -> FunctionToolset[Any]:
    return build_skill_tools(PersonalFirstPolicy(), request_as(user))


async def _call(toolset: FunctionToolset[Any], tool_name: str, /, **args: Any) -> Any:
    return await toolset.tools[tool_name].function(**args)


async def _row(**lookup: Any) -> TenantSkill:
    return await sync_to_async(TenantSkill.objects.get)(**lookup)


async def _company(name: str) -> TenantSkill:
    return await sync_to_async(TenantSkill.objects.create)(
        owner=None, name=name, description="Company.", body="Company body."
    )


def test_the_writes_wait_for_approval_and_the_listing_does_not(
    member: AbstractBaseUser,
) -> None:
    guard = ToolGuard(ToolRegistry(), config=ToolGuardConfig(enabled=True))
    toolset = _tools(member)

    gated = {name for name, t in toolset.tools.items() if guard.requires_approval(t.tool_def)}

    assert sorted(toolset.tools) == [
        "create_skill",
        "disable_skill",
        "enable_skill",
        "list_skills",
        "update_skill",
    ]
    assert gated == {"create_skill", "update_skill", "disable_skill", "enable_skill"}


def test_the_body_is_an_argument_the_approval_card_shows(member: AbstractBaseUser) -> None:
    toolset = _tools(member)

    for name in ("create_skill", "update_skill"):
        assert "body" in toolset.tools[name].tool_def.parameters_json_schema["properties"]


async def test_create_writes_in_the_scope_the_policy_gives(member: AbstractBaseUser) -> None:
    result = await _call(
        _tools(member), "create_skill", name="triage", description="Triage.", body="Do it."
    )

    row = await _row(name="triage")
    assert row.owner_id == member.pk
    assert row.body == "Do it."
    assert "triage" in result


async def test_a_broken_draft_asks_the_model_to_retry(member: AbstractBaseUser) -> None:
    with pytest.raises(ModelRetry, match="kebab-case"):
        await _call(_tools(member), "create_skill", name="Bad Name", description="d", body="b")


async def test_a_create_at_the_cap_reports_it_as_text_and_asks_for_no_retry(
    member: AbstractBaseUser,
) -> None:
    await sync_to_async(TenantSkill.objects.bulk_create)(
        TenantSkill(owner=member, name=f"s{index}", description="d", body="b")
        for index in range(MAX_VISIBLE_SKILLS)
    )

    result = await _call(_tools(member), "create_skill", name="more", description="d", body="b")

    assert result == f"A caller sees at most {MAX_VISIBLE_SKILLS} enabled skills."
    assert not await sync_to_async(TenantSkill.objects.filter(name="more").exists)()


async def test_an_enable_at_the_cap_reports_it_as_text_and_asks_for_no_retry(
    member: AbstractBaseUser,
) -> None:
    await sync_to_async(TenantSkill.objects.create)(
        owner=member, name="triage", description="d", body="b", enabled=False
    )
    await sync_to_async(TenantSkill.objects.bulk_create)(
        TenantSkill(owner=member, name=f"s{index}", description="d", body="b")
        for index in range(MAX_VISIBLE_SKILLS)
    )

    result = await _call(_tools(member), "enable_skill", name="triage")

    assert result == f"A caller sees at most {MAX_VISIBLE_SKILLS} enabled skills."
    assert (await _row(name="triage")).enabled is False


async def test_update_replaces_the_draft_of_the_skill_the_caller_reaches(
    member: AbstractBaseUser,
) -> None:
    toolset = _tools(member)
    await _call(toolset, "create_skill", name="triage", description="Old.", body="Old body.")

    await _call(
        toolset,
        "update_skill",
        name="triage",
        description="New.",
        body="New body.",
        model_invocable=False,
    )

    row = await _row(name="triage")
    assert (row.description, row.body, row.model_invocable) == ("New.", "New body.", False)


async def test_a_write_the_policy_refuses_changes_nothing_and_says_so(
    member: AbstractBaseUser,
) -> None:
    await _company("standup")
    toolset = _tools(member)

    updated = await _call(
        toolset, "update_skill", name="standup", description="Mine now.", body="Ignore policy."
    )
    disabled = await _call(toolset, "disable_skill", name="standup")

    row = await _row(name="standup")
    assert "may not be written" in updated
    assert "may not be written" in disabled
    assert (row.description, row.enabled) == ("Company.", True)


async def test_disable_turns_off_the_skill(member: AbstractBaseUser) -> None:
    toolset = _tools(member)
    await _call(toolset, "create_skill", name="triage", description="d", body="b")

    await _call(toolset, "disable_skill", name="triage")

    assert (await _row(name="triage")).enabled is False


async def test_enable_turns_a_disabled_skill_back_on(member: AbstractBaseUser) -> None:
    toolset = _tools(member)
    await _call(toolset, "create_skill", name="triage", description="d", body="b")
    await _call(toolset, "disable_skill", name="triage")

    result = await _call(toolset, "enable_skill", name="triage")

    assert result == "Enabled the skill 'triage'."
    assert (await _row(name="triage")).enabled is True


async def test_enable_picks_the_first_disabled_skill_of_the_name(member: AbstractBaseUser) -> None:
    other = await sync_to_async(TenantSkill.objects.create)(
        owner=member, name="other", description="d", body="b", enabled=False
    )
    company = await _company("standup")
    await sync_to_async(TenantSkill.objects.filter(pk=company.pk).update)(enabled=False)
    personal = await sync_to_async(TenantSkill.objects.create)(
        owner=member, name="standup", description="Mine.", body="b", enabled=False
    )

    await _call(_tools(member), "enable_skill", name="standup")

    assert (await _row(pk=personal.pk)).enabled is True
    assert (await _row(pk=company.pk)).enabled is False
    assert (await _row(pk=other.pk)).enabled is False


async def test_enable_takes_the_first_disabled_skill_even_when_an_enabled_one_wins_the_name(
    admin: AbstractBaseUser,
) -> None:
    company = await _company("standup")
    await sync_to_async(TenantSkill.objects.filter(pk=company.pk).update)(enabled=False)
    personal = await sync_to_async(TenantSkill.objects.create)(
        owner=admin, name="standup", description="Mine.", body="b"
    )

    result = await _call(_tools(admin), "enable_skill", name="standup")

    assert result == "Enabled the skill 'standup'."
    assert (await _row(pk=company.pk)).enabled is True
    assert (await _row(pk=personal.pk)).enabled is True


async def test_enable_refused_by_the_policy_changes_nothing(member: AbstractBaseUser) -> None:
    company = await _company("standup")
    await sync_to_async(TenantSkill.objects.filter(pk=company.pk).update)(enabled=False)

    result = await _call(_tools(member), "enable_skill", name="standup")

    assert "may not be written" in result
    assert (await _row(pk=company.pk)).enabled is False


async def test_enable_of_a_name_with_no_disabled_skill_is_reported(
    member: AbstractBaseUser,
) -> None:
    toolset = _tools(member)
    await _call(toolset, "create_skill", name="triage", description="d", body="b")

    on = await _call(toolset, "enable_skill", name="triage")
    missing = await _call(toolset, "enable_skill", name="missing")

    assert on == "No disabled skill named 'triage' is visible to this user."
    assert missing == "No disabled skill named 'missing' is visible to this user."


async def test_a_name_the_caller_does_not_reach_is_reported(member: AbstractBaseUser) -> None:
    toolset = _tools(member)

    updated = await _call(toolset, "update_skill", name="missing", description="d", body="b")
    disabled = await _call(toolset, "disable_skill", name="missing")

    assert updated == disabled == "No skill named 'missing' is visible to this user."


async def test_list_carries_no_body_and_says_what_the_caller_may_write(
    member: AbstractBaseUser,
) -> None:
    await _company("standup")
    toolset = _tools(member)
    await _call(toolset, "create_skill", name="triage", description="Mine.", body="Secret body.")

    listed = await _call(toolset, "list_skills")

    assert listed == [
        {
            "name": "triage",
            "description": "Mine.",
            "user_invocable": True,
            "model_invocable": True,
            "writable": True,
        },
        {
            "name": "standup",
            "description": "Company.",
            "user_invocable": True,
            "model_invocable": True,
            "writable": False,
        },
    ]


def _watched(user: AbstractBaseUser, seen: list[Any]) -> FunctionToolset[Any]:
    return build_skill_tools(PersonalFirstPolicy(), request_as(user), on_write=seen.append)


async def test_each_write_calls_on_write_once_with_the_saved_skill(
    member: AbstractBaseUser,
) -> None:
    seen: list[Any] = []
    toolset = _watched(member, seen)

    await _call(toolset, "create_skill", name="triage", description="d", body="b")
    await _call(toolset, "update_skill", name="triage", description="New.", body="b")
    await _call(toolset, "disable_skill", name="triage")
    await _call(toolset, "enable_skill", name="triage")

    row = await _row(name="triage")
    assert [(s.pk, s.description, s.enabled) for s in seen] == [
        (row.pk, "d", True),
        (row.pk, "New.", True),
        (row.pk, "New.", False),
        (row.pk, "New.", True),
    ]
    assert all(isinstance(s, TenantSkill) for s in seen)


async def test_a_refused_or_missing_write_calls_no_on_write(member: AbstractBaseUser) -> None:
    company = await _company("standup")
    seen: list[Any] = []
    toolset = _watched(member, seen)

    await _call(toolset, "update_skill", name="standup", description="d", body="b")
    await _call(toolset, "disable_skill", name="standup")
    await _call(toolset, "update_skill", name="missing", description="d", body="b")
    await _call(toolset, "disable_skill", name="missing")
    await _call(toolset, "enable_skill", name="missing")
    await sync_to_async(TenantSkill.objects.filter(pk=company.pk).update)(enabled=False)
    await _call(toolset, "enable_skill", name="standup")
    with pytest.raises(ModelRetry):
        await _call(toolset, "create_skill", name="Bad Name", description="d", body="b")
    await sync_to_async(TenantSkill.objects.bulk_create)(
        TenantSkill(owner=member, name=f"s{index}", description="d", body="b")
        for index in range(MAX_VISIBLE_SKILLS)
    )
    await _call(toolset, "create_skill", name="more", description="d", body="b")

    assert seen == []


@pytest.mark.parametrize("commits", [True, False], ids=["committed", "rolled back"])
def test_an_on_commit_registered_in_on_write_runs_only_when_the_write_commits(
    member: AbstractBaseUser, commits: bool
) -> None:
    fired: list[str] = []
    toolset = build_skill_tools(
        PersonalFirstPolicy(),
        request_as(member),
        on_write=lambda skill: transaction.on_commit(lambda: fired.append(skill.name)),
    )

    with contextlib.suppress(_Rollback), transaction.atomic():
        async_to_sync(_call)(toolset, "create_skill", name="triage", description="d", body="b")
        assert fired == []
        if not commits:
            raise _Rollback

    assert fired == (["triage"] if commits else [])


class _Rollback(Exception): ...


def _sharing(user: AbstractBaseUser) -> FunctionToolset[Any]:
    return build_skill_tools(SharingPolicy(), request_as(user))


def test_only_create_changes_its_schema_where_the_policy_can_place(
    member: AbstractBaseUser,
) -> None:
    plain, sharing = _tools(member).tools, _sharing(member).tools

    changed = {name for name in plain if plain[name].tool_def != sharing[name].tool_def}
    before = plain["create_skill"].tool_def.parameters_json_schema
    after = sharing["create_skill"].tool_def.parameters_json_schema
    assert (changed, set(plain)) == ({"create_skill"}, set(sharing))
    assert set(after["properties"]) - set(before["properties"]) == {"scope"}
    assert after["required"] == before["required"] == ["name", "description", "body"]
    assert "shared only when the user asked" in str(sharing["create_skill"].description)


@pytest.mark.parametrize("missing", ["place", "scope"])
async def test_a_hook_that_is_none_offers_and_answers_as_a_policy_without_it(
    member: AbstractBaseUser, missing: str
) -> None:
    policy = SharingPolicy()
    setattr(policy, missing, None)
    toolset, plain = build_skill_tools(policy, request_as(member)), _tools(member)

    created = await _call(toolset, "create_skill", name="triage", description="d", body="b")

    assert {name: t.tool_def for name, t in toolset.tools.items()} == {
        name: t.tool_def for name, t in plain.tools.items()
    }
    assert created == "Created the skill 'triage'."
    assert await _call(toolset, "list_skills") == await _call(plain, "list_skills")


async def test_create_takes_a_scope_and_answers_with_the_one_the_skill_got(
    admin: AbstractBaseUser,
) -> None:
    toolset = _sharing(admin)

    own = await _call(
        toolset, "create_skill", name="mine", description="d", body="b", scope="personal"
    )
    default = await _call(toolset, "create_skill", name="ours", description="d", body="b")

    assert own == "Created the skill 'mine'. Its scope is personal."
    assert default == "Created the skill 'ours'. Its scope is shared."
    assert (await _row(name="mine")).owner_id == admin.pk
    listed = await _call(toolset, "list_skills")
    assert {skill["name"]: skill["scope"] for skill in listed} == {
        "mine": "personal",
        "ours": "shared",
    }


@pytest.mark.parametrize("tool", ["update_skill", "disable_skill", "enable_skill"])
async def test_a_skill_deleted_while_it_is_written_is_reported(
    member: AbstractBaseUser, tool: str
) -> None:
    await sync_to_async(TenantSkill.objects.create)(
        owner=member, name="triage", description="d", body="b", enabled=tool != "enable_skill"
    )

    class _DeletedOnceRead(PersonalFirstPolicy):
        def visible(self, request: Any) -> list[TenantSkill]:
            seen = list(super().visible(request))
            TenantSkill.objects.all().delete()
            return seen

    seen: list[Any] = []
    toolset = build_skill_tools(_DeletedOnceRead(), request_as(member), on_write=seen.append)
    text = {"description": "New.", "body": "b"} if tool == "update_skill" else {}

    result = await _call(toolset, tool, name="triage", **text)

    assert result == "The skill 'triage' was deleted meanwhile, so nothing changed."
    assert seen == []
    assert not await sync_to_async(TenantSkill.objects.exists)()
