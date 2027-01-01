from __future__ import annotations

import logging
import re
from collections.abc import Callable
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from django.core.exceptions import ImproperlyConfigured, PermissionDenied, ValidationError
from django.db import connection, models
from django.http import HttpRequest
from django.test.utils import isolate_apps

from django_spec_agents.contrib.agent_users.agent_user_resolver import AgentUserResolver
from django_spec_agents.contrib.agent_users.create_agent_user import create_agent_user
from django_spec_agents.contrib.agent_users.models import AgentUser
from django_spec_agents.named_agents import (
    MAX_HANDLE_LENGTH,
    MAX_INSTRUCTIONS_LENGTH,
    AbstractNamedAgent,
    AgentLimits,
    NamedAgentCreating,
    NamedAgentDraft,
    NamedAgentLimiting,
    NamedAgentProvisioning,
    NamedAgentRecording,
    create_named_agent,
    disable_named_agent,
    enable_named_agent,
    set_agent_limits,
    update_named_agent,
)
from django_spec_agents.named_agents.resolve_named_agent import resolve_named_agent
from tests.named_agents.testapp.models import TeamAgent, TeamPolicy
from tests.routines.conftest import request_as

DRAFT = NamedAgentDraft("Weekly report", "Sums up the week.", "Be brief.")
LIMITS = AgentLimits(Decimal("0.5"), None, ["refund", "look_up", "refund"])
WRITES: dict[str, Callable[[HttpRequest, TeamAgent], TeamAgent]] = {
    "updated": lambda request, agent: update_named_agent(request, agent, DRAFT),
    "limited": lambda request, agent: set_agent_limits(request, agent, LIMITS),
    "enabled": enable_named_agent,
    "disabled": disable_named_agent,
}


class OpenPolicy(TeamPolicy):
    """A policy with every optional hook: each caller creates agents, and staff set limits."""

    def __init__(self) -> None:
        self.wrote: list[tuple[Any, str, str]] = []

    def new_agent(self, request: HttpRequest) -> TeamAgent | None:
        return TeamAgent(sponsor=request.user, charter_day_usd=Decimal(2), charter_tools=["refund"])

    def provision(self, request: HttpRequest, agent: TeamAgent) -> None:
        agent.identity_key = create_agent_user(agent.handle).identity_key

    def can_set_limits(self, request: HttpRequest, agent: TeamAgent) -> bool:
        return request.user.is_staff

    def after_write(self, request: HttpRequest, agent: TeamAgent, change: str) -> None:
        self.wrote.append((request.user, agent.handle, change))


@pytest.fixture
def policy(monkeypatch: pytest.MonkeyPatch) -> OpenPolicy:
    policy = OpenPolicy()
    monkeypatch.setattr(TeamAgent, "agent_policy", classmethod(lambda cls: policy))
    resolver = classmethod(lambda cls: AgentUserResolver())
    monkeypatch.setattr(TeamAgent, "identity_resolver", resolver)
    return policy


def _create(user: Any, draft: NamedAgentDraft = DRAFT) -> TeamAgent:
    return create_named_agent(TeamAgent, request_as(user), draft, agent_id="support")


def _saved_nothing() -> bool:
    return not (TeamAgent.objects.exists() or AgentUser.objects.exists())


def _staff(user: Any) -> Any:
    user.is_staff = True
    user.save()
    return user


def test_creating_makes_an_agent_that_runs_and_the_account_it_acts_as(
    policy: OpenPolicy, sponsor: Any
) -> None:
    agent = TeamAgent.objects.get(pk=_create(sponsor).pk)

    assert re.fullmatch(r"weekly-report-[0-9a-f]{12}", agent.handle)
    assert (agent.name, agent.description, agent.instructions) == (
        "Weekly report",
        "Sums up the week.",
        "Be brief.",
    )
    assert (agent.agent_id, agent.sponsor, agent.charter_day_usd) == ("support", sponsor, 2)
    assert agent.charter_tools == []
    account = resolve_named_agent(TeamAgent, agent.handle)
    assert account.username == agent.handle
    assert not account.has_usable_password()


def test_a_name_used_twice_makes_two_agents_with_accounts_of_their_own(
    policy: OpenPolicy, sponsor: Any, ana: Any
) -> None:
    ana.email = "ana@example.com"
    ana.save()
    first, second = _create(sponsor), _create(ana)

    assert first.name == second.name and first.handle != second.handle
    accounts = {resolve_named_agent(TeamAgent, agent.handle) for agent in (first, second)}
    assert len(accounts) == 2


@pytest.mark.parametrize(
    ("name", "stem"),
    [("週報", "agent"), ("", "agent"), ("_Ünï code!_", "uni-code"), ("x" * 120, "x" * 51)],
)
def test_any_name_makes_a_handle(policy: OpenPolicy, sponsor: Any, name: str, stem: str) -> None:
    handle = _create(sponsor, NamedAgentDraft(name, "", "")).handle

    assert re.fullmatch(rf"{stem}-[0-9a-f]{{12}}", handle) and len(handle) <= MAX_HANDLE_LENGTH


def test_a_handle_that_is_taken_gets_a_longer_ending(
    policy: OpenPolicy, sponsor: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("secrets.token_hex", lambda size: "7f" * size)

    handles = [_create(sponsor).handle for _ in range(3)]

    assert handles == [f"weekly-report-{'7f' * size}" for size in (6, 7, 8)]


def test_a_handle_the_host_sets_is_kept_and_refused_once_taken(
    policy: OpenPolicy, sponsor: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    def helper(request: HttpRequest) -> TeamAgent:
        return TeamAgent(sponsor=request.user, handle="helper")

    monkeypatch.setattr(policy, "new_agent", helper)
    assert _create(sponsor).handle == "helper"

    with pytest.raises(ValidationError) as refused:
        _create(sponsor)
    assert list(refused.value.message_dict) == ["handle"]


def test_an_error_in_the_hosts_hook_leaves_neither_agent_nor_account(
    policy: OpenPolicy, sponsor: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    def provision(request: HttpRequest, agent: TeamAgent) -> None:
        create_agent_user(agent.handle)
        raise RuntimeError("no seat left")

    monkeypatch.setattr(policy, "provision", provision)

    with pytest.raises(RuntimeError, match="no seat left"):
        _create(sponsor)
    assert _saved_nothing()
    assert not get_user_model().objects.exclude(pk=sponsor.pk).exists()


@pytest.mark.parametrize("account", ["missing", "none", "deactivated", "async", "no-resolver"])
def test_an_agent_whose_account_cannot_act_is_never_saved(
    policy: OpenPolicy, sponsor: Any, monkeypatch: pytest.MonkeyPatch, account: str
) -> None:
    async def later(agent: Any) -> Any:
        return sponsor

    answers = {
        "none": lambda agent: None,
        "deactivated": lambda agent: SimpleNamespace(is_active=False),
        "async": later,
    }
    if account == "missing":
        monkeypatch.setattr(policy, "provision", None)
    else:
        found = answers.get(account)
        resolver = None if found is None else SimpleNamespace(principal_for=found)
        monkeypatch.setattr(TeamAgent, "identity_resolver", classmethod(lambda cls: resolver))

    with pytest.raises(ImproperlyConfigured, match="async" if account == "async" else "provision"):
        _create(sponsor)
    assert _saved_nothing()


def test_an_account_that_exists_needs_no_provision(
    policy: OpenPolicy, sponsor: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    shared = create_agent_user("shared")

    def new_agent(request: HttpRequest) -> TeamAgent:
        return TeamAgent(sponsor=request.user, identity_key="shared")

    monkeypatch.setattr(policy, "new_agent", new_agent)
    monkeypatch.setattr(policy, "provision", None)

    assert resolve_named_agent(TeamAgent, _create(sponsor).handle) == shared.user


def test_a_policy_without_the_hooks_lets_nobody_create_or_limit(
    triage: TeamAgent, sponsor: Any
) -> None:
    hooks = (NamedAgentCreating, NamedAgentProvisioning, NamedAgentLimiting, NamedAgentRecording)
    assert not any(isinstance(TeamPolicy(), hook) for hook in hooks)
    assert all(isinstance(OpenPolicy(), hook) for hook in hooks)

    with pytest.raises(PermissionDenied, match="may not create"):
        _create(sponsor)
    with pytest.raises(PermissionDenied, match="may not set the limits"):
        set_agent_limits(request_as(_staff(sponsor)), triage, LIMITS)

    assert update_named_agent(request_as(sponsor), triage, DRAFT).name == "Weekly report"
    assert TeamAgent.objects.get().charter_tools == []


def test_a_caller_the_host_gives_no_agent_or_cannot_write_creates_none(
    policy: OpenPolicy, sponsor: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    with monkeypatch.context() as patch:
        patch.setattr(policy, "new_agent", lambda request: None)
        with pytest.raises(PermissionDenied, match="may not create"):
            _create(sponsor)
    monkeypatch.setattr(policy, "can_write", lambda request, agent: agent.name != DRAFT.name)
    with pytest.raises(PermissionDenied, match="may not be written"):
        _create(sponsor)
    assert _saved_nothing()


@pytest.mark.parametrize("hook", ["new_agent", "provision"])
def test_an_async_hook_fails_and_saves_nothing(
    policy: OpenPolicy, sponsor: Any, monkeypatch: pytest.MonkeyPatch, hook: str
) -> None:
    async def later(*args: Any) -> None: ...

    monkeypatch.setattr(policy, hook, later)

    with pytest.raises(ImproperlyConfigured, match=rf"{hook}\(\) .* is async"):
        _create(sponsor)
    assert _saved_nothing()


@pytest.mark.parametrize("what", ["saved", "another model"])
def test_a_hook_that_returns_anything_but_an_unsaved_agent_is_refused(
    policy: OpenPolicy, triage: TeamAgent, sponsor: Any, monkeypatch: pytest.MonkeyPatch, what: str
) -> None:
    given = triage if what == "saved" else AgentUser()
    monkeypatch.setattr(policy, "new_agent", lambda request: given)

    with pytest.raises(ImproperlyConfigured, match="unsaved named_agents_testapp.TeamAgent"):
        _create(sponsor)


def test_a_model_with_no_policy_is_written_by_nobody(
    triage: TeamAgent, sponsor: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(TeamAgent, "agent_policy", classmethod(lambda cls: None))

    with pytest.raises(ImproperlyConfigured, match="has no agent_policy"):
        disable_named_agent(request_as(sponsor), triage)


def test_an_enabled_agent_nobody_answers_for_is_not_created_and_a_disabled_one_is(
    policy: OpenPolicy, ana: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    with pytest.raises(ValidationError) as refused:
        _create(ana)
    assert refused.value.error_dict["enabled"][0].code == "needs_sponsor"
    assert _saved_nothing()

    monkeypatch.setattr(policy, "new_agent", lambda request: TeamAgent(sponsor=ana, enabled=False))
    assert not _create(ana).enabled


@pytest.mark.parametrize(
    ("draft", "field"),
    [
        (NamedAgentDraft("x" * 121, "", ""), "name"),
        (NamedAgentDraft("x", "x" * 301, ""), "description"),
        (NamedAgentDraft("x", "", "x" * (MAX_INSTRUCTIONS_LENGTH + 1)), "instructions"),
        (NamedAgentDraft("x", "", "ignore this"), "instructions"),
    ],
)
def test_a_broken_draft_names_its_field_and_writes_nothing(
    policy: OpenPolicy,
    triage: TeamAgent,
    sponsor: Any,
    monkeypatch: pytest.MonkeyPatch,
    draft: NamedAgentDraft,
    field: str,
) -> None:
    def scan(text: str, *, source: str) -> Any:
        return SimpleNamespace(flagged=text.startswith("ignore"), summary=lambda: "")

    monkeypatch.setattr(policy, "scanner", SimpleNamespace(scan=scan), raising=False)

    for write in (
        lambda: _create(sponsor, draft),
        lambda: update_named_agent(request_as(sponsor), triage, draft),
    ):
        with pytest.raises(ValidationError) as refused:
            write()
        assert list(refused.value.message_dict) == [field]
    assert (TeamAgent.objects.get().name, AgentUser.objects.exists()) == ("", False)


def test_an_edit_from_an_old_copy_leaves_a_pause_and_everything_else_alone(
    policy: OpenPolicy, triage: TeamAgent, sponsor: Any
) -> None:
    TeamAgent.objects.update(
        enabled=False, paused_reason="Too costly.", agent_id="billing", charter_tools=["look_up"]
    )
    draft = NamedAgentDraft(" Weekly\nreport ", " Sums up. ", "\nBe brief.\n")

    update_named_agent(request_as(sponsor), triage, draft)

    row = TeamAgent.objects.get()
    assert (row.name, row.description, row.instructions) == (
        "Weekly report",
        "Sums up.",
        "Be brief.",
    )
    assert (row.enabled, row.paused_reason) == (False, "Too costly.")
    assert (row.agent_id, row.charter_tools) == ("billing", ["look_up"])
    assert row.updated_at > triage.updated_at
    assert (triage.name, triage.enabled) == ("", True)


def test_limits_are_replaced_by_a_caller_the_policy_lets(
    policy: OpenPolicy, triage: TeamAgent, sponsor: Any
) -> None:
    with pytest.raises(PermissionDenied, match="may not set the limits"):
        set_agent_limits(request_as(sponsor), triage, LIMITS)
    TeamAgent.objects.update(charter_day_usd=3, enabled=False, paused_reason="Too costly.")

    set_agent_limits(request_as(_staff(sponsor)), triage, LIMITS)

    row = TeamAgent.objects.get()
    assert (row.charter_run_usd, row.charter_day_usd) == (Decimal("0.5"), None)
    assert row.charter_tools == ["refund", "look_up"]
    assert (row.enabled, row.paused_reason) == (False, "Too costly.")


def test_the_policy_is_asked_about_the_limits_as_they_would_be(
    policy: OpenPolicy, triage: TeamAgent, sponsor: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    def no_refunds(request: HttpRequest, agent: TeamAgent) -> bool:
        return "refund" not in agent.charter_tools

    monkeypatch.setattr(policy, "can_set_limits", no_refunds)

    with pytest.raises(PermissionDenied, match="may not set the limits"):
        set_agent_limits(request_as(sponsor), triage, LIMITS)


@pytest.mark.parametrize(
    ("limits", "field"),
    [
        (AgentLimits(Decimal(-1), None, []), "charter_run_usd"),
        (AgentLimits(None, Decimal("NaN"), []), "charter_day_usd"),
        (AgentLimits(None, Decimal("0.00001"), []), "charter_day_usd"),
        (AgentLimits(None, None, "refund"), "charter_tools"),
        (AgentLimits(None, None, [""]), "charter_tools"),
        (AgentLimits(None, None, [7]), "charter_tools"),  # ty: ignore[invalid-argument-type]
    ],
)
def test_a_broken_limit_names_its_field(
    policy: OpenPolicy, triage: TeamAgent, sponsor: Any, limits: AgentLimits, field: str
) -> None:
    with pytest.raises(ValidationError) as refused:
        set_agent_limits(request_as(_staff(sponsor)), triage, limits)
    assert list(refused.value.message_dict) == [field]


def test_an_agent_is_turned_off_whatever_its_texts_and_on_again_with_no_reason_left(
    policy: OpenPolicy, triage: TeamAgent, sponsor: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(policy, "scanner", object(), raising=False)
    TeamAgent.objects.update(instructions="x" * (MAX_INSTRUCTIONS_LENGTH + 1))

    assert not disable_named_agent(request_as(sponsor), triage).enabled
    TeamAgent.objects.update(paused_reason="Too costly.")
    disable_named_agent(request_as(sponsor), triage)
    assert TeamAgent.objects.get().paused_reason == "Too costly."

    enable_named_agent(request_as(sponsor), triage)
    row = TeamAgent.objects.get()
    assert (row.enabled, row.paused_reason) == (True, "")


def test_turning_on_an_agent_nobody_answers_for_takes_a_caller_who_will(
    policy: OpenPolicy, triage: TeamAgent, sponsor: Any, ana: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(policy, "can_write", lambda request, agent: True)
    TeamAgent.objects.update(enabled=False, sponsor=None)

    for user, answers in ((sponsor, False), (ana, True)):
        with pytest.raises(ValidationError) as refused:
            enable_named_agent(request_as(user), triage, answer_for_it=answers)
        assert refused.value.error_dict["enabled"][0].code == "needs_sponsor"
    with pytest.raises(PermissionDenied, match="signed-in"):
        enable_named_agent(request_as(AnonymousUser()), triage, answer_for_it=True)
    assert TeamAgent.objects.get().sponsor is None

    enable_named_agent(request_as(sponsor), triage, answer_for_it=True)
    row = TeamAgent.objects.get()
    assert (row.enabled, row.sponsor) == (True, sponsor)

    TeamAgent.objects.update(enabled=False)
    ana.email = "ana@example.com"
    enable_named_agent(request_as(ana), triage, answer_for_it=True)
    assert TeamAgent.objects.get().sponsor == sponsor


def test_a_caller_answers_for_an_enabled_agent_whose_sponsor_was_lost(
    policy: OpenPolicy, triage: TeamAgent, sponsor: Any, ana: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(policy, "can_write", lambda request, agent: True)
    TeamAgent.objects.update(sponsor=None)

    with pytest.raises(ValidationError) as unanswered:
        enable_named_agent(request_as(sponsor), triage)
    assert unanswered.value.error_dict["enabled"][0].code == "needs_sponsor"
    with pytest.raises(ValidationError):
        enable_named_agent(request_as(ana), triage, answer_for_it=True)
    assert TeamAgent.objects.get().sponsor is None

    enable_named_agent(request_as(sponsor), triage, answer_for_it=True)

    assert TeamAgent.objects.get().sponsor == sponsor


@pytest.mark.parametrize("change", WRITES)
@pytest.mark.parametrize("refuses", ["the row", "the result", "asynchronously"])
def test_each_write_asks_about_the_row_and_the_result(
    policy: OpenPolicy,
    triage: TeamAgent,
    sponsor: Any,
    monkeypatch: pytest.MonkeyPatch,
    change: str,
    refuses: str,
) -> None:
    TeamAgent.objects.update(enabled=change != "enabled")
    before = TeamAgent.objects.values().get()
    asked: list[dict[str, Any]] = []

    def can_write(request: HttpRequest, agent: TeamAgent) -> bool:
        asked.append({field: getattr(agent, field) for field in before})
        return refuses == "the result" and len(asked) == 1

    async def later(request: HttpRequest, agent: TeamAgent) -> bool:
        return True

    monkeypatch.setattr(policy, "can_write", later if refuses == "asynchronously" else can_write)

    with pytest.raises(PermissionDenied, match="may not be written"):
        WRITES[change](request_as(_staff(sponsor)), triage)
    assert TeamAgent.objects.values().get() == before
    if refuses != "asynchronously":
        assert asked[0] == before
        assert [row == before for row in asked[1:]] == [False] * (refuses == "the result")


@pytest.mark.parametrize(
    ("change", "fields"),
    [
        ("updated", {"name", "description", "instructions", "updated_at"}),
        ("limited", {"charter_run_usd", "charter_day_usd", "charter_tools", "updated_at"}),
        ("enabled", {"enabled"}),
        ("disabled", {"enabled"}),
    ],
)
def test_each_write_saves_its_own_fields_alone(
    policy: OpenPolicy,
    triage: TeamAgent,
    sponsor: Any,
    monkeypatch: pytest.MonkeyPatch,
    change: str,
    fields: set[str],
) -> None:
    TeamAgent.objects.update(enabled=change != "enabled")
    saved: list[set[str]] = []
    save = TeamAgent.save

    def spy(agent: TeamAgent, **kwargs: Any) -> None:
        saved.append(set(kwargs.get("update_fields") or ()))
        save(agent, **kwargs)

    monkeypatch.setattr(TeamAgent, "save", spy)

    WRITES[change](request_as(_staff(sponsor)), triage)

    assert saved == [fields]


def test_an_async_yes_lets_nobody_create_or_set_limits(
    policy: OpenPolicy, triage: TeamAgent, sponsor: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def yes(request: HttpRequest, agent: TeamAgent) -> bool:
        return True

    monkeypatch.setattr(policy, "can_set_limits", yes)
    with pytest.raises(PermissionDenied, match="may not set the limits"):
        set_agent_limits(request_as(_staff(sponsor)), triage, LIMITS)
    monkeypatch.setattr(policy, "can_write", yes)
    with pytest.raises(PermissionDenied, match="may not be written"):
        _create(sponsor)


@pytest.mark.parametrize("change", WRITES)
def test_a_row_that_is_gone_is_said_to_be(
    policy: OpenPolicy, triage: TeamAgent, sponsor: Any, change: str
) -> None:
    TeamAgent.objects.all().delete()

    with pytest.raises(TeamAgent.DoesNotExist):
        WRITES[change](request_as(sponsor), triage)


@pytest.mark.django_db(transaction=True)
def test_the_host_hears_of_each_write_once_it_is_committed_and_of_no_other(
    policy: OpenPolicy, sponsor: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    request = request_as(_staff(sponsor))
    agent = _create(sponsor)
    for change in ("updated", "limited", "disabled", "disabled", "enabled", "enabled"):
        WRITES[change](request, agent)
    with pytest.raises(ValidationError):
        update_named_agent(request, agent, NamedAgentDraft("x" * 121, "", ""))

    changes = ["created", "updated", "limited", "disabled", "enabled"]
    assert policy.wrote == [(sponsor, agent.handle, change) for change in changes]


@pytest.mark.django_db(transaction=True)
def test_a_write_stands_when_what_records_it_is_async(
    policy: OpenPolicy,
    triage: TeamAgent,
    sponsor: Any,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    async def later(*args: Any) -> None: ...

    monkeypatch.setattr(policy, "after_write", later)

    with caplog.at_level(logging.ERROR):
        disable_named_agent(request_as(sponsor), triage)

    assert not TeamAgent.objects.get().enabled
    assert "after_write() of named_agents_testapp.TeamAgent's policy is async" in caplog.text


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("missing", ["name", "description", "instructions"])
def test_a_model_without_one_of_the_texts_is_written_without_it(sponsor: Any, missing: str) -> None:
    class HostPolicy(OpenPolicy):
        def new_agent(self, request: HttpRequest) -> Any:
            return HostAgent(sponsor=request.user)

    policy = HostPolicy()
    body = {
        "__module__": __name__,
        "Meta": type("Meta", (), {"app_label": "named_agents_testapp"}),
        "sponsor": models.ForeignKey(
            get_user_model(), null=True, on_delete=models.SET_NULL, related_name="+"
        ),
        "agent_policy": classmethod(lambda cls: policy),
        "identity_resolver": classmethod(lambda cls: AgentUserResolver()),
        missing: None,
    }
    with isolate_apps():
        HostAgent: Any = type("HostAgent", (AbstractNamedAgent,), body)
    texts = {"name": "Helper", "description": "Helps.", "instructions": "Be brief.", missing: ""}
    request = request_as(sponsor)

    with connection.schema_editor() as editor:
        editor.create_model(HostAgent)
    try:
        agent = create_named_agent(HostAgent, request, NamedAgentDraft(**texts), agent_id="support")
        update_named_agent(request, agent, NamedAgentDraft(**{**texts, missing: " "}))
        kept = HostAgent.objects.values(*(text for text in texts if text != missing)).get()
        with pytest.raises(ValidationError) as on_create:
            create_named_agent(HostAgent, request, DRAFT, agent_id="support")
        with pytest.raises(ValidationError) as on_update:
            update_named_agent(request, agent, DRAFT)
        assert HostAgent.objects.count() == 1
    finally:
        with connection.schema_editor() as editor:
            editor.delete_model(HostAgent)

    assert kept == {text: value for text, value in texts.items() if text != missing}
    assert agent.handle.startswith("agent-" if missing == "name" else "helper-")
    assert list(on_create.value.message_dict) == list(on_update.value.message_dict) == [missing]
