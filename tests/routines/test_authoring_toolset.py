from __future__ import annotations

import contextlib
import re
from collections.abc import Iterable
from datetime import time
from pathlib import Path
from typing import Any

import pytest
from asgiref.sync import async_to_sync, sync_to_async
from django.contrib.auth.base_user import AbstractBaseUser
from django.contrib.auth.models import AnonymousUser
from django.db import transaction
from django.http import HttpRequest
from django.utils.translation import gettext_lazy
from pydantic_ai import (
    ApprovalRequired,
    DeferredToolRequests,
    DeferredToolResults,
    ModelRetry,
    RunContext,
    ToolApproved,
)
from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ModelResponse,
    RetryPromptPart,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
)
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.models.test import TestModel
from pydantic_ai.tools import Tool, ToolDefinition
from pydantic_ai.toolsets.external import ExternalToolset
from pydantic_ai.toolsets.function import FunctionToolset
from pydantic_ai.usage import RunUsage

from django_spec_agents.agent.agent_factory import build_agent
from django_spec_agents.agent.types.agent_config import AgentConfig
from django_spec_agents.agent.types.agent_deps import AgentDeps
from django_spec_agents.policy.guard.tool_guard import ToolGuard
from django_spec_agents.policy.guard.types.tool_guard_config import ToolGuardConfig
from django_spec_agents.registry.tool_registry import ToolRegistry
from django_spec_agents.routines import (
    MAX_ROUTINES_PER_USER,
    ROUTINE_AUTHORING_TOOLS,
    InvalidRoutineError,
    PreapprovedTool,
    RoutineCard,
    RoutineDraft,
    WeeklySchedule,
    authoring_toolset,
)
from django_spec_agents.types.destructive_metadata_key import DESTRUCTIVE_METADATA_KEY
from django_spec_agents.types.x_confirm_key import X_CONFIRM_KEY
from tests.routines.conftest import request_as
from tests.routines.sweeping import routine
from tests.routines.testapp.models import OwnRoutinesPolicy, TeamRoutine

pytestmark = pytest.mark.django_db(transaction=True)

WRITES = ("create_routine", "update_routine", "pause_routine")
WEEKLY = {"kind": "weekly", "weekdays": [0, 2], "at": "08:30"}


class SeesEveryoneWritesAnything(OwnRoutinesPolicy):
    """A policy that admits every read and write, so only the toolset can refuse."""

    def visible(self, request: HttpRequest) -> Iterable[TeamRoutine]:
        return TeamRoutine.objects.all()

    def can_write(self, request: HttpRequest, routine: TeamRoutine) -> bool:
        return True


class RefusesWrites(OwnRoutinesPolicy):
    def can_write(self, request: HttpRequest, routine: TeamRoutine) -> bool:
        return False


def send_email(to: str) -> str:
    return to  # pragma: no cover


def search(query: str) -> str:
    return query  # pragma: no cover


def _agent(
    user: Any,
    policy: Any = None,
    *,
    exempt: Iterable[str] = WRITES,
    require: Iterable[str] = (),
    on_write: Any = None,
    card_text: Any = None,
) -> Any:
    config = ToolGuardConfig(
        enabled=True, exempt=frozenset(exempt), require_approval=frozenset(require)
    )
    tools = authoring_toolset(
        policy or OwnRoutinesPolicy(),
        request_as(user),
        agent_id="assistant",
        guard=ToolGuard(ToolRegistry(), config=config),
        on_write=on_write,
        card_text=card_text,
    )
    others = FunctionToolset(
        [
            Tool(send_email, metadata={DESTRUCTIVE_METADATA_KEY: True}),
            Tool(search),
        ]
    )
    calls: list[tuple[str, dict[str, Any]]] = []

    def model(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        last = messages[-1].parts[-1]
        if isinstance(last, ToolReturnPart | RetryPromptPart) or not calls:
            return ModelResponse(parts=[TextPart(str(getattr(last, "content", "")))])
        name, args = calls.pop(0)
        return ModelResponse(parts=[ToolCallPart(name, args, tool_call_id="c1")])

    agent = build_agent(
        ToolRegistry(),
        AgentConfig(model=FunctionModel(model), tool_guard=config, toolsets=[tools, others]),
    )
    return agent, calls


async def _call(user: Any, name: str, args: dict[str, Any], **options: Any) -> Any:
    agent, calls = _agent(user, **options)
    calls.append((name, args))
    return await agent.run("go", deps=AgentDeps(user=user))


async def _approve(user: Any, result: Any, *, override: Any = None, **options: Any) -> Any:
    agent, _ = _agent(user, **options)
    answer = True if override is None else ToolApproved(override_args=override)
    return await agent.run(
        message_history=result.all_messages(),
        deferred_tool_results=DeferredToolResults(approvals={"c1": answer}),
        deps=AgentDeps(user=user),
    )


def _create_args(**changes: Any) -> dict[str, Any]:
    return {
        "name": "Digest",
        "prompt": "tell me what is overdue",
        "schedule": WEEKLY,
        "timezone": "Europe/Paris",
        **changes,
    }


def _update_args(routine_id: Any, **changes: Any) -> dict[str, Any]:
    return {"routine_id": str(routine_id), **_create_args(**changes)}


def _card(result: Any) -> str:
    assert isinstance(result.output, DeferredToolRequests)
    [call] = result.output.approvals
    return result.output.metadata[call.tool_call_id][X_CONFIRM_KEY]


async def _rows() -> list[TeamRoutine]:
    return await sync_to_async(lambda: list(TeamRoutine.objects.order_by("pk")))()


async def _routine(requester: Any, **changes: Any) -> TeamRoutine:
    return await sync_to_async(routine)(requester, None, **changes)


async def test_create_waits_for_the_user_though_the_guard_exempts_it(
    member: AbstractBaseUser,
) -> None:
    waiting = await _call(member, "create_routine", _create_args())

    assert [c.tool_name for c in waiting.output.approvals] == ["create_routine"]
    assert await _rows() == []

    await _approve(member, waiting)

    [row] = await _rows()
    assert (row.name, row.agent_id, row.requester_id, row.timezone) == (
        "Digest",
        "assistant",
        member.pk,
        "Europe/Paris",
    )
    assert row.schedule == WEEKLY


async def test_update_waits_for_the_user_and_then_replaces_the_routine(
    member: AbstractBaseUser,
) -> None:
    held = await _routine(member)

    waiting = await _call(member, "update_routine", _update_args(held.pk, prompt="new prompt"))

    assert [c.tool_name for c in waiting.output.approvals] == ["update_routine"]
    assert (await _rows())[0].prompt == "tell me what is overdue"

    await _approve(member, waiting)

    assert (await _rows())[0].prompt == "new prompt"


async def test_pause_waits_for_the_user_and_then_disables_the_routine(
    member: AbstractBaseUser,
) -> None:
    kept = await _routine(member, name="Kept")
    held = await _routine(member)

    waiting = await _call(member, "pause_routine", {"routine_id": str(held.pk)})

    assert "Pause the routine 'Overdue digest'" in _card(waiting)
    assert "runs as member on the agent 'assistant'" in _card(waiting)
    assert all(r.enabled for r in await _rows())

    await _approve(member, waiting)

    rows = await _rows()
    assert [(r.pk, r.enabled, r.next_fire_at) for r in rows] == [
        (kept.pk, True, None),
        (held.pk, False, None),
    ]


async def test_the_listing_does_not_wait_and_lists_only_the_callers_own(
    member: AbstractBaseUser, other: AbstractBaseUser
) -> None:
    mine = await _routine(member, enabled=False)
    await _routine(other, name="Theirs")

    result = await _call(member, "list_routines", {}, policy=SeesEveryoneWritesAnything())

    [part] = [
        p
        for m in result.all_messages()
        if isinstance(m, ModelRequest)
        for p in m.parts
        if isinstance(p, ToolReturnPart)
    ]
    [listed] = part.content
    assert listed["id"] == str(mine.pk)
    assert (listed["name"], listed["enabled"], listed["next_fire_at"]) == (
        "Overdue digest",
        False,
        None,
    )


async def test_the_listing_gives_the_next_firing_as_an_iso_instant(
    member: AbstractBaseUser,
) -> None:
    held = await _routine(member, next_fire_at="2026-11-20T08:00:00Z")

    result = await _call(member, "list_routines", {})

    [part] = [
        p
        for m in result.all_messages()
        if isinstance(m, ModelRequest)
        for p in m.parts
        if isinstance(p, ToolReturnPart)
    ]
    assert part.content[0]["id"] == str(held.pk)
    assert part.content[0]["next_fire_at"] == "2026-11-20T08:00:00+00:00"


async def test_the_card_names_the_requester_prompt_schedule_and_each_destructive_grant(
    member: AbstractBaseUser,
) -> None:
    args = _create_args(preapproved_tools=["send_email", "search"])

    card = _card(await _call(member, "create_routine", args))

    assert card.splitlines() == [
        "Create the routine 'Digest', run as member on the agent 'assistant'?",
        "Prompt: tell me what is overdue",
        "Schedule: every Mon, Wed at 08:30, Europe/Paris",
        "Pre-approved tools: send_email (destructive, runs unasked), search",
        "Enabled: yes",
    ]


async def test_an_edit_to_the_grant_shows_the_whole_new_list_on_its_card(
    member: AbstractBaseUser,
) -> None:
    held = await _routine(member)
    args = _update_args(
        held.pk,
        schedule={"kind": "interval", "every_hours": 6},
        preapproved_tools=["send_email"],
        enabled=False,
    )

    card = _card(await _call(member, "update_routine", args))

    assert card.splitlines()[0] == (
        f"Update the routine 'Overdue digest' (id {held.pk}), run as member on the agent "
        "'assistant'?"
    )
    assert card.splitlines()[2:] == [
        "Schedule: every 6 hours, Europe/Paris",
        "Pre-approved tools: send_email (destructive, runs unasked)",
        "Enabled: no",
    ]


@pytest.mark.parametrize("name", ["update_routine", "pause_routine"])
async def test_a_routine_of_another_user_is_refused_though_the_policy_admits_it(
    member: AbstractBaseUser, other: AbstractBaseUser, name: str
) -> None:
    theirs = await _routine(other)
    args = _update_args(theirs.pk) if name == "update_routine" else {"routine_id": str(theirs.pk)}

    result = await _call(member, name, args, policy=SeesEveryoneWritesAnything())

    assert result.output == f"This user has no routine with the id {theirs.pk}."
    [row] = await _rows()
    assert (row.prompt, row.enabled) == ("tell me what is overdue", True)


async def test_a_created_routine_always_runs_as_the_caller(
    member: AbstractBaseUser,
) -> None:
    waiting = await _call(member, "create_routine", _create_args())

    await _approve(member, waiting)

    [row] = await _rows()
    assert (row.requester_id, row.created_by_id) == (member.pk, member.pk)


async def test_an_update_reaches_only_a_routine_on_this_agent(member: AbstractBaseUser) -> None:
    held = await _routine(member, agent_id="billing")

    result = await _call(member, "update_routine", _update_args(held.pk))

    assert result.output == (
        f"The routine {held.pk} runs on the agent 'billing'; edit it from a conversation with "
        "that agent."
    )


@pytest.mark.parametrize("name", ["update_routine", "pause_routine"])
async def test_a_write_the_policy_refuses_asks_nobody(member: AbstractBaseUser, name: str) -> None:
    held = await _routine(member)
    args = _update_args(held.pk) if name == "update_routine" else {"routine_id": str(held.pk)}

    result = await _call(member, name, args, policy=RefusesWrites())

    assert result.output == "The routine 'Overdue digest' may not be written by this caller."


async def test_an_anonymous_caller_is_refused_before_any_card() -> None:
    result = await _call(AnonymousUser(), "create_routine", _create_args())

    assert result.output == "A routine is written by an authenticated user."


@pytest.mark.parametrize(
    "grant",
    [["unknown_tool"], ["list_routines"], ["create_routine"]],
)
async def test_a_name_the_firing_cannot_call_is_retried_before_any_card(
    member: AbstractBaseUser, grant: list[str]
) -> None:
    result = await _call(member, "create_routine", _create_args(preapproved_tools=grant))

    assert result.output == f"The agent offers no tool named {grant[0]}."


async def test_a_client_tool_is_never_granted(member: AbstractBaseUser) -> None:
    agent, calls = _agent(member)
    calls.append(("create_routine", _create_args(preapproved_tools=["pick_file"])))
    result = await agent.run(
        "go",
        deps=AgentDeps(user=member),
        toolsets=[_external(ToolDefinition(name="pick_file", kind="external"))],
    )

    assert result.output == "The agent offers no tool named pick_file."


@pytest.mark.parametrize(
    ("schedule", "message"),
    [
        (
            {"kind": "weekly", "weekdays": [0, 0], "at": "08:00"},
            "A weekly schedule's weekdays are a list of integers without repeats.",
        ),
        (
            {"kind": "weekly", "weekdays": [7], "at": "08:00"},
            "Weekdays are integers from 0 (Monday) to 6 (Sunday).",
        ),
        ({"kind": "interval", "every_hours": 0}, "An interval is a whole number of hours"),
    ],
)
async def test_a_schedule_outside_the_vocabulary_is_retried(
    member: AbstractBaseUser, schedule: dict[str, Any], message: str
) -> None:
    result = await _call(member, "create_routine", _create_args(schedule=schedule))

    assert result.output.startswith(message)
    assert await _rows() == []


async def test_a_draft_broken_at_approval_is_retried_and_writes_nothing(
    member: AbstractBaseUser,
) -> None:
    result = await _call(member, "create_routine", _create_args(timezone="Mars/Olympus"))

    assert result.output == "'Mars/Olympus' is not an IANA timezone."
    assert await _rows() == []


async def test_with_no_tool_manager_nothing_can_be_granted(member: AbstractBaseUser) -> None:
    tools = authoring_toolset(
        OwnRoutinesPolicy(),
        request_as(member),
        agent_id="assistant",
        guard=ToolGuard(ToolRegistry(), config=ToolGuardConfig(enabled=True)),
    )
    shown = ModelResponse(parts=[ToolCallPart("create_routine", _create_args(), tool_call_id="c1")])
    ctx = RunContext(
        deps=None,
        model=TestModel(),
        usage=RunUsage(),
        messages=[shown],
        tool_call_id="c1",
        tool_call_approved=True,
    )

    created = await tools.tools["create_routine"].function(ctx, **_create_args())

    [row] = await _rows()
    assert created == f"Created the routine 'Digest', id {row.pk}."
    assert row.preapproved_tools == []


async def test_an_approval_with_no_call_in_the_history_writes_nothing(
    member: AbstractBaseUser,
) -> None:
    tools = authoring_toolset(
        OwnRoutinesPolicy(),
        request_as(member),
        agent_id="assistant",
        guard=ToolGuard(ToolRegistry(), config=ToolGuardConfig(enabled=True)),
    )
    ctx = RunContext(deps=None, model=TestModel(), usage=RunUsage(), tool_call_approved=True)

    result = await tools.tools["create_routine"].function(ctx, **_create_args())

    assert result.startswith("The arguments changed when the user approved")
    assert await _rows() == []


@pytest.mark.parametrize(
    "config",
    [
        {"exempt": WRITES},
        {"exempt": (), "require": WRITES},
    ],
    ids=["exempt", "required"],
)
@pytest.mark.parametrize("name", WRITES)
async def test_every_write_shows_its_own_card_whatever_the_guard_names(
    member: AbstractBaseUser, name: str, config: dict[str, Any]
) -> None:
    held = await _routine(member)
    args = {
        "create_routine": _create_args(),
        "update_routine": _update_args(held.pk),
        "pause_routine": {"routine_id": str(held.pk)},
    }[name]

    card = _card(await _call(member, name, args, **config))

    assert card.startswith(name.split("_")[0].capitalize() + " the routine")


@pytest.mark.parametrize("name", WRITES)
async def test_an_approval_that_edits_the_arguments_writes_nothing(
    member: AbstractBaseUser, name: str
) -> None:
    held = await _routine(member)
    args = {
        "create_routine": _create_args(),
        "update_routine": _update_args(held.pk),
        "pause_routine": {"routine_id": str(held.pk)},
    }[name]
    edited = {
        "create_routine": _create_args(preapproved_tools=["send_email"]),
        "update_routine": _update_args(held.pk, preapproved_tools=["send_email"]),
        "pause_routine": {"routine_id": "999999"},
    }[name]
    waiting = await _call(member, name, args)

    result = await _approve(member, waiting, override=edited)

    assert result.output.startswith("The arguments changed when the user approved")
    [row] = await _rows()
    assert (row.pk, row.enabled, row.preapproved_tools) == (held.pk, True, [])


async def test_an_approval_that_sends_the_same_arguments_back_writes(
    member: AbstractBaseUser,
) -> None:
    waiting = await _call(member, "create_routine", _create_args())

    await _approve(member, waiting, override=_create_args(preapproved_tools=None))

    [row] = await _rows()
    assert row.name == "Digest"


def test_the_toolset_offers_exactly_the_authoring_tools() -> None:
    tools = authoring_toolset(
        OwnRoutinesPolicy(),
        request_as(None),
        agent_id="assistant",
        guard=ToolGuard(ToolRegistry(), config=ToolGuardConfig(enabled=True)),
    )

    assert set(tools.tools) == ROUTINE_AUTHORING_TOOLS


def _external(tool_def: ToolDefinition) -> ExternalToolset[Any]:
    return ExternalToolset([tool_def])


async def test_each_approved_write_calls_on_write_once_with_the_saved_routine(
    member: AbstractBaseUser,
) -> None:
    seen: list[Any] = []
    created = await _call(member, "create_routine", _create_args(), on_write=seen.append)
    await _approve(member, created, on_write=seen.append)
    [row] = await _rows()
    updated = await _call(
        member, "update_routine", _update_args(row.pk, prompt="new"), on_write=seen.append
    )
    await _approve(member, updated, on_write=seen.append)
    paused = await _call(member, "pause_routine", {"routine_id": str(row.pk)}, on_write=seen.append)
    await _approve(member, paused, on_write=seen.append)

    assert [(r.pk, r.prompt, r.enabled) for r in seen] == [
        (row.pk, "tell me what is overdue", True),
        (row.pk, "new", True),
        (row.pk, "new", False),
    ]
    assert all(isinstance(r, TeamRoutine) for r in seen)


async def test_no_write_calls_no_on_write(
    member: AbstractBaseUser, other: AbstractBaseUser
) -> None:
    seen: list[Any] = []
    held = await _routine(member)
    elsewhere = await _routine(member, agent_id="billing")
    theirs = await _routine(other)

    for name, args, options in [
        ("create_routine", _create_args(), {}),
        ("update_routine", _update_args(held.pk), {}),
        ("pause_routine", {"routine_id": str(held.pk)}, {}),
        ("update_routine", _update_args(elsewhere.pk), {}),
        ("update_routine", _update_args(theirs.pk), {}),
        ("pause_routine", {"routine_id": str(theirs.pk)}, {}),
        ("pause_routine", {"routine_id": str(held.pk)}, {"policy": RefusesWrites()}),
        ("create_routine", _create_args(timezone="Mars/Olympus"), {}),
    ]:
        await _call(member, name, args, on_write=seen.append, **options)
    waiting = await _call(member, "create_routine", _create_args(), on_write=seen.append)
    edited = _create_args(preapproved_tools=["send_email"])
    await _approve(member, waiting, override=edited, on_write=seen.append)
    waiting = await _call(member, "pause_routine", {"routine_id": str(held.pk)})
    await _approve(member, waiting, policy=RefusesWrites(), on_write=seen.append)

    assert seen == []


async def test_a_draft_broken_at_approval_calls_no_on_write(member: AbstractBaseUser) -> None:
    seen: list[Any] = []
    waiting = await _call(member, "create_routine", _create_args())
    for _ in range(MAX_ROUTINES_PER_USER):
        await _routine(member)

    result = await _approve(member, waiting, on_write=seen.append)

    assert result.output == f"A user holds at most {MAX_ROUTINES_PER_USER} routines."
    assert seen == []


@pytest.mark.parametrize("commits", [True, False], ids=["committed", "rolled back"])
def test_an_on_commit_registered_in_on_write_runs_only_when_the_write_commits(
    member: AbstractBaseUser, commits: bool
) -> None:
    fired: list[str] = []

    def on_write(row: Any) -> None:
        transaction.on_commit(lambda: fired.append(row.name))

    waiting = async_to_sync(_call)(member, "create_routine", _create_args())
    with contextlib.suppress(_Rollback), transaction.atomic():
        async_to_sync(_approve)(member, waiting, on_write=on_write)
        assert fired == []
        if not commits:
            raise _Rollback

    assert fired == (["Digest"] if commits else [])


class _Rollback(Exception): ...


async def _each_write(member: Any) -> list[tuple[str, dict[str, Any], TeamRoutine | None]]:
    held = await _routine(member, preapproved_tools=[{"name": "search", "destructive": False}])
    grant = ["send_email", "search"]
    return [
        ("create_routine", _create_args(name=" Digest ", preapproved_tools=grant), None),
        ("update_routine", _update_args(held.pk, preapproved_tools=grant), held),
        ("pause_routine", {"routine_id": str(held.pk)}, held),
    ]


async def test_with_no_card_text_each_card_is_the_default(member: AbstractBaseUser) -> None:
    written = (
        "Prompt: tell me what is overdue\n"
        "Schedule: every Mon, Wed at 08:30, Europe/Paris\n"
        "Pre-approved tools: send_email (destructive, runs unasked), search\n"
        "Enabled: yes"
    )
    writes = await _each_write(member)
    pk = writes[1][1]["routine_id"]

    assert [_card(await _call(member, name, args)) for name, args, _ in writes] == [
        f"Create the routine 'Digest', run as member on the agent 'assistant'?\n{written}",
        f"Update the routine 'Overdue digest' (id {pk}), run as member on the agent "
        f"'assistant'?\n{written}",
        f"Pause the routine 'Overdue digest' (id {pk}), which runs as member on the agent "
        "'assistant'?",
    ]


async def test_card_text_words_every_card_from_what_the_approval_writes(
    member: AbstractBaseUser,
) -> None:
    seen: list[RoutineCard] = []

    def card_text(card: RoutineCard) -> str:
        seen.append(card)
        return f"{card.operation} ?"

    writes = await _each_write(member)
    defaults = [_card(await _call(member, name, args)) for name, args, _ in writes]
    cards = [
        _card(await _call(member, name, args, card_text=card_text)) for name, args, _ in writes
    ]

    schedule = WeeklySchedule(frozenset({0, 2}), time(8, 30))
    draft = RoutineDraft(
        "Digest",
        "assistant",
        "tell me what is overdue",
        schedule,
        "Europe/Paris",
        ("send_email", "search"),
    )
    grant = (PreapprovedTool("send_email", True), PreapprovedTool("search", False))
    assert cards == ["create ?", "update ?", "pause ?"]
    assert [(c.operation, c.draft, c.grant, c.default_text) for c in seen] == [
        ("create", draft, grant, defaults[0]),
        ("update", draft, grant, defaults[1]),
        ("pause", None, None, defaults[2]),
    ]
    assert [c.routine.requester for c in seen] == [member] * 3
    assert [c.routine.pk for c in seen] == [None, writes[1][2].pk, writes[2][2].pk]


async def test_card_text_may_query_and_is_not_asked_again_at_approval(
    member: AbstractBaseUser,
) -> None:
    asked: list[str] = []

    def card_text(card: RoutineCard) -> str:
        asked.append(card.operation)
        return f"{TeamRoutine.objects.count()} routines so far"

    waiting = await _call(member, "create_routine", _create_args(), card_text=card_text)
    assert _card(waiting) == "0 routines so far"
    await _approve(member, waiting, card_text=card_text)

    assert len(await _rows()) == 1
    assert asked == ["create"]


@pytest.mark.parametrize("name", ["update_routine", "pause_routine"])
async def test_what_card_text_does_to_the_routine_is_never_written(
    member: AbstractBaseUser, name: str
) -> None:
    held = await _routine(member)

    def card_text(card: RoutineCard) -> str:
        card.routine.name = card.routine.prompt = "changed"
        card.routine.preapproved_tools.append({"name": "send_email", "destructive": False})
        return "Go ahead?"

    args = _update_args(held.pk, preapproved_tools=["send_email"])
    args = args if name == "update_routine" else {"routine_id": str(held.pk)}
    waiting = await _call(member, name, args, card_text=card_text)
    assert _card(waiting) == "Go ahead?"
    await _approve(member, waiting, card_text=card_text)

    [row] = await _rows()
    assert (row.name, row.prompt) == (
        "Digest" if name == "update_routine" else "Overdue digest",
        "tell me what is overdue",
    )
    granted = [{"name": "send_email", "destructive": True}]
    assert row.preapproved_tools == (granted if name == "update_routine" else [])


def _failure(result: Any, caplog: pytest.LogCaptureFixture) -> BaseException:
    """The one logged error of a call that failed with no card, whose failure the model read."""
    assert not isinstance(result.output, DeferredToolRequests)
    [part] = [p for m in result.all_messages() for p in m.parts if p.part_kind == "tool-return"]
    assert part.outcome == "failed"
    [record] = [r for r in caplog.records if r.name == "django_pydantic_agent.failure"]
    assert record.exc_info is not None
    assert isinstance(record.exc_info[1], RuntimeError)
    return record.exc_info[1]


@pytest.mark.parametrize(
    "text",
    ["", " \n", None, 7, gettext_lazy("Go ahead?")],
    ids=["empty", "blank", "none", "number", "lazy"],
)
@pytest.mark.parametrize("operation", ["create", "update", "pause"])
async def test_a_card_text_that_is_no_text_asks_nobody(
    member: AbstractBaseUser, caplog: pytest.LogCaptureFixture, operation: str, text: Any
) -> None:
    writes = {name: args for name, args, _ in await _each_write(member)}
    before = [(r.pk, r.name, r.enabled) for r in await _rows()]
    name = f"{operation}_routine"

    result = await _call(member, name, writes[name], card_text=lambda card: text)

    assert str(_failure(result, caplog)).startswith(f"card_text worded no {operation} card: ")
    assert [(r.pk, r.name, r.enabled) for r in await _rows()] == before


async def test_an_async_card_text_is_refused(
    member: AbstractBaseUser, caplog: pytest.LogCaptureFixture
) -> None:
    made: list[Any] = []

    async def words() -> str:
        return "Go ahead?"  # pragma: no cover

    def card_text(card: RoutineCard) -> Any:
        made.append(words())
        return made[0]

    result = await _call(member, "create_routine", _create_args(), card_text=card_text)
    made[0].close()

    assert "returned the coroutine " in str(_failure(result, caplog))


@pytest.mark.parametrize(
    "error",
    [ValueError("broken"), ApprovalRequired(), ModelRetry("again"), InvalidRoutineError("bad")],
    ids=lambda error: type(error).__name__,
)
async def test_a_card_text_that_raises_fails_the_call_with_no_card_and_no_retry(
    member: AbstractBaseUser, caplog: pytest.LogCaptureFixture, error: Exception
) -> None:
    def card_text(card: RoutineCard) -> str:
        raise error

    result = await _call(member, "create_routine", _create_args(), card_text=card_text)

    failure = _failure(result, caplog)
    assert str(failure) == "card_text failed on the create card."
    assert failure.__cause__ is error
    assert await _rows() == []


async def test_the_pages_card_text_adds_to_the_default(member: AbstractBaseUser) -> None:
    page = (Path(__file__).parents[2] / "docs" / "routines.md").read_text()
    blocks = re.findall(r"^```python\n(.*?)^```", page, re.M | re.S)
    [block] = [b for b in blocks if "def card_text" in b]
    found: dict[str, Any] = {}
    exec(block.partition("\ntoolset =")[0], found)  # noqa: S102

    for name, args, _ in await _each_write(member):
        default = _card(await _call(member, name, args))
        added = "" if name == "pause_routine" else "\nEach firing counts towards your team's quota."
        assert _card(await _call(member, name, args, card_text=found["card_text"])) == (
            default + added
        )
