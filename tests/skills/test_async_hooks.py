from __future__ import annotations

import gc
import warnings
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any, cast

import pytest
from asgiref.sync import async_to_sync
from django.contrib.auth.models import AbstractBaseUser

from django_spec_agents import who_manages
from django_spec_agents.skills import (
    InvalidSkillError,
    SkillDraft,
    build_skill_tools,
    change_skill_scope,
    create_skill,
    update_skill,
)
from tests.skills.conftest import request_as
from tests.skills.testapp.models import SharingPolicy, TenantSkill

# The tools write through `sync_to_async`.
pytestmark = pytest.mark.django_db(transaction=True)

DRAFT = SkillDraft(name="triage", description="Sort.", body="Sort them.")
NO_SCOPE = ("scope", "The scope of a skill cannot be chosen here.")

# An `async def` hook, and a plain one that hands back a coroutine, as a decorated one may.
both_kinds = pytest.mark.parametrize("plain", [False, True], ids=["async-def", "plain-def"])


def _policy(hook: str, answer: Any, *, plain: bool = False) -> Any:
    """`SharingPolicy` with `hook` made async, answering `answer` if anyone awaited it."""

    async def asked(self: Any, *args: Any, **kwargs: Any) -> Any:
        return answer

    def handing_on(self: Any, *args: Any, **kwargs: Any) -> Any:
        return asked(self, *args, **kwargs)

    return type("_AsyncPolicy", (SharingPolicy,), {hook: handing_on if plain else asked})()


def _outcome(call: Callable[[], Any]) -> Any:
    """What `call` answered, or its refusal's field and text, once no coroutine was left over."""
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        try:
            outcome = call()
        except InvalidSkillError as error:
            outcome = (error.field, str(error))
        gc.collect()
    assert [str(w.message) for w in caught if "never awaited" in str(w.message)] == []
    return outcome


def _stored(owner: AbstractBaseUser | None, name: str = "triage") -> TenantSkill:
    return TenantSkill.objects.create(
        owner=owner, created_by=owner, name=name, description="Sort.", body="Sort them."
    )


def _tool(policy: Any, user: AbstractBaseUser, name: str, /, **args: Any) -> Any:
    toolset = build_skill_tools(policy, request_as(user))
    return async_to_sync(toolset.tools[name].function)(**args)


@both_kinds
def test_an_async_managed_labels_nothing_and_is_logged(
    member: AbstractBaseUser, caplog: pytest.LogCaptureFixture, plain: bool
) -> None:
    policy = _policy("managed", None, plain=plain)

    assert _outcome(lambda: who_manages(policy, request_as(member), TenantSkill())) is None
    assert "_AsyncPolicy.managed is async" in caplog.text


@both_kinds
def test_an_async_name_taken_refuses_every_write_that_asks_it(
    member: AbstractBaseUser, admin: AbstractBaseUser, caplog: pytest.LogCaptureFixture, plain: bool
) -> None:
    policy, mine, staff = _policy("name_taken", False, plain=plain), request_as(member), admin
    refused = ("name", "Whether the name 'triage' is free cannot be checked here.")
    other, company = _stored(member, "other"), _stored(None)
    company.created_by = staff
    company.save()

    assert _outcome(lambda: create_skill(policy, mine, DRAFT)) == refused
    assert _outcome(lambda: update_skill(policy, mine, other, DRAFT)) == refused
    move = _outcome(lambda: change_skill_scope(policy, request_as(staff), company, "personal"))

    assert move == refused
    assert sorted(TenantSkill.objects.values_list("name", "owner")) == [
        ("other", member.pk),
        ("triage", None),
    ]
    assert caplog.text.count("_AsyncPolicy.name_taken is async") == 3


@both_kinds
def test_an_async_place_saves_no_skill_in_another_scope_than_was_asked(
    admin: AbstractBaseUser, caplog: pytest.LogCaptureFixture, plain: bool
) -> None:
    policy, request = _policy("place", None, plain=plain), request_as(admin)

    assert _outcome(lambda: create_skill(policy, request, DRAFT, scope="personal")) == NO_SCOPE
    assert _outcome(lambda: create_skill(policy, request, DRAFT, scope="shared")) == NO_SCOPE
    assert not TenantSkill.objects.exists()
    company = _stored(None)
    company.created_by = admin
    company.save()
    assert _outcome(lambda: change_skill_scope(policy, request, company, "personal")) == NO_SCOPE
    assert TenantSkill.objects.get().owner is None
    assert caplog.text.count("_AsyncPolicy.place is async") == 3


@both_kinds
def test_an_async_scope_moves_no_stored_skill(
    member: AbstractBaseUser, caplog: pytest.LogCaptureFixture, plain: bool
) -> None:
    policy, skill = _policy("scope", "personal", plain=plain), _stored(member)

    moved = _outcome(lambda: change_skill_scope(policy, request_as(member), skill, "personal"))

    assert moved == NO_SCOPE
    assert "_AsyncPolicy.scope is async" in caplog.text


def test_an_async_scope_lets_no_new_skill_choose_one(
    member: AbstractBaseUser, caplog: pytest.LogCaptureFixture
) -> None:
    policy, request = _policy("scope", "personal"), request_as(member)

    assert _outcome(lambda: create_skill(policy, request, DRAFT, scope="personal")) == NO_SCOPE
    assert not TenantSkill.objects.exists()
    assert "_AsyncPolicy.scope is async" in caplog.text


@both_kinds
def test_the_tools_say_no_scope_where_the_hook_is_async(
    member: AbstractBaseUser, caplog: pytest.LogCaptureFixture, plain: bool
) -> None:
    policy = _policy("scope", "personal", plain=plain)

    created = _outcome(
        lambda: _tool(policy, member, "create_skill", name="a", description="d", body="b")
    )
    [listed] = _outcome(lambda: _tool(policy, member, "list_skills"))

    assert created == "Created the skill 'a'."
    assert "scope" not in listed
    assert "_AsyncPolicy.scope is async" in caplog.text


@pytest.mark.parametrize("hook", ["scope", "place"])
def test_the_create_tool_offers_no_scope_the_policy_cannot_give(
    member: AbstractBaseUser, hook: str
) -> None:
    tools = build_skill_tools(_policy(hook, "personal"), request_as(member)).tools

    assert "scope" not in tools["create_skill"].tool_def.parameters_json_schema["properties"]


@both_kinds
def test_async_reserved_names_refuse_the_write(
    member: AbstractBaseUser, caplog: pytest.LogCaptureFixture, plain: bool
) -> None:
    policy = _policy("reserved_names", (), plain=plain)

    outcome = _outcome(lambda: create_skill(policy, request_as(member), DRAFT))

    assert outcome == ("name", "Whether the name 'triage' is free cannot be checked here.")
    assert not TenantSkill.objects.exists()
    assert "_AsyncPolicy.reserved_names is async" in caplog.text


class _AsyncScanner:
    async def scan(self, content: str, *, source: str = "") -> Any:
        return SimpleNamespace(flagged=False, summary=lambda: "")


def test_an_async_scanner_passes_no_text(
    member: AbstractBaseUser, caplog: pytest.LogCaptureFixture
) -> None:
    policy: Any = SharingPolicy()
    policy.scanner = _AsyncScanner()

    outcome = _outcome(lambda: create_skill(policy, request_as(member), DRAFT))

    assert outcome == (
        "description",
        "The skill description was refused by the content scanner: it gave no answer.",
    )
    assert not TenantSkill.objects.exists()
    _stored(member)
    assert _outcome(lambda: _tool(policy, member, "list_skills")) == []
    assert "_AsyncScanner.scan is async" in caplog.text


def test_an_async_place_leaves_the_scope_the_sync_hook_tells(member: AbstractBaseUser) -> None:
    policy = _policy("place", None)
    _stored(member)

    [listed] = _outcome(lambda: _tool(policy, member, "list_skills"))
    created = _outcome(
        lambda: _tool(policy, member, "create_skill", name="a", description="d", body="b")
    )

    assert listed["scope"] == "personal"
    assert created == "Created the skill 'a'. Its scope is personal."


@pytest.mark.parametrize(("hook", "logged"), [("scope", 1), ("place", 0)])
def test_a_list_of_skills_logs_an_async_hook_once_at_most(
    member: AbstractBaseUser, caplog: pytest.LogCaptureFixture, hook: str, logged: int
) -> None:
    for name in ("a", "b", "c"):
        _stored(member, name)
    toolset = build_skill_tools(_policy(hook, "personal"), request_as(member))
    caplog.clear()

    listed = _outcome(lambda: async_to_sync(cast("Any", toolset.tools["list_skills"].function))())

    assert len(listed) == 3
    assert len(caplog.records) == logged
