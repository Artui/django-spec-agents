from __future__ import annotations

from collections.abc import Iterable
from dataclasses import asdict, replace
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.http import HttpRequest
from pydantic_ai.tools import ToolDefinition

from django_spec_agents.named_agents.utils import steward_answers
from django_spec_agents.policy.guard.tool_guard import ToolGuard
from django_spec_agents.routines.abstract_routine import AbstractRoutine
from django_spec_agents.routines.invalid_routine_error import InvalidRoutineError
from django_spec_agents.routines.next_fire_at import next_fire_at
from django_spec_agents.routines.pin_preapproved_tools import pin_preapproved_tools
from django_spec_agents.routines.routine_write_refused_error import RoutineWriteRefusedError
from django_spec_agents.routines.schedule_to_json import schedule_to_json
from django_spec_agents.routines.types.max_routine_agent_id_length import (
    MAX_ROUTINE_AGENT_ID_LENGTH,
)
from django_spec_agents.routines.types.max_routine_name_length import MAX_ROUTINE_NAME_LENGTH
from django_spec_agents.routines.types.max_routine_prompt_length import (
    MAX_ROUTINE_PROMPT_LENGTH,
)
from django_spec_agents.routines.types.preapproved_tool import PreapprovedTool
from django_spec_agents.routines.types.routine_draft import RoutineDraft
from django_spec_agents.routines.types.routine_policy import RoutinePolicy


def zone(key: str) -> ZoneInfo:
    """The IANA zone `key` names; raises `InvalidRoutineError` for one `zoneinfo` cannot load."""
    try:
        return ZoneInfo(key)
    except (ZoneInfoNotFoundError, ValueError, TypeError) as error:
        raise InvalidRoutineError(
            f"{key!r} is not an IANA timezone.",
            field="timezone",
            code="timezone_unknown",
            params={"timezone": str(key)},
        ) from error


def clean_draft(draft: RoutineDraft) -> RoutineDraft:
    """`draft` stripped, its grant deduplicated; raises `InvalidRoutineError` on a broken rule."""
    cleaned = replace(
        draft,
        name=draft.name.strip(),
        agent_id=draft.agent_id.strip(),
        prompt=draft.prompt.strip(),
        preapproved_tools=tuple(dict.fromkeys(draft.preapproved_tools)),
    )
    if not cleaned.name or len(cleaned.name) > MAX_ROUTINE_NAME_LENGTH:
        raise InvalidRoutineError(
            f"A routine needs a name of at most {MAX_ROUTINE_NAME_LENGTH} characters.",
            field="name",
            code="name_too_long" if cleaned.name else "name_required",
            params={"limit": MAX_ROUTINE_NAME_LENGTH},
        )
    if not cleaned.agent_id or len(cleaned.agent_id) > MAX_ROUTINE_AGENT_ID_LENGTH:
        raise InvalidRoutineError(
            f"A routine names the agent it runs in at most {MAX_ROUTINE_AGENT_ID_LENGTH} "
            "characters.",
            field="agent_id",
            code="agent_too_long" if cleaned.agent_id else "agent_required",
            params={"limit": MAX_ROUTINE_AGENT_ID_LENGTH},
        )
    if not cleaned.prompt or len(cleaned.prompt) > MAX_ROUTINE_PROMPT_LENGTH:
        raise InvalidRoutineError(
            f"A routine needs a prompt of at most {MAX_ROUTINE_PROMPT_LENGTH} characters.",
            field="prompt",
            code="prompt_too_long" if cleaned.prompt else "prompt_required",
            params={"limit": MAX_ROUTINE_PROMPT_LENGTH},
        )
    zone(cleaned.timezone)
    return cleaned


def require_user(request: HttpRequest) -> object:
    """The caller's user, the requester of what they create; refuses an anonymous caller."""
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated:
        raise RoutineWriteRefusedError("A routine is written by an authenticated user.")
    return user


def decides_duties(policy: RoutinePolicy[Any]) -> bool:
    """Whether the policy speaks for standing duties; `is True`, so a stub or a mock is silent."""
    return getattr(policy, "decides_standing_duties", False) is True


def stewarded_handles(model: type[AbstractRoutine], user: Any) -> list[str]:
    """The agents `user` may still answer for; an anonymous user would match every orphan."""
    agents = model.named_agent_model()
    if agents is None or user is None or not user.is_authenticated:
        return []
    stewarded = agents._default_manager.filter(steward=user.pk)
    return [agent.handle for agent in stewarded if steward_answers(agent)]


def apply_draft(
    routine: AbstractRoutine,
    draft: RoutineDraft,
    grant: Iterable[PreapprovedTool],
    now: datetime,
) -> None:
    """Copy a cleaned `draft` and its pinned `grant` onto `routine`, unsaved, and reschedule it."""
    schedule = schedule_to_json(draft.schedule)
    unchanged = (
        routine.enabled
        and routine.next_fire_at is not None
        and routine.schedule == schedule
        and routine.timezone == draft.timezone
    )
    routine.name = draft.name
    routine.agent_id = draft.agent_id
    routine.prompt = draft.prompt
    routine.schedule = schedule
    routine.timezone = draft.timezone
    routine.preapproved_tools = [asdict(tool) for tool in grant]
    if draft.enabled:
        routine.paused_reason = ""
    routine.enabled = draft.enabled
    if not draft.enabled:
        routine.next_fire_at = None
    elif not unchanged:
        routine.next_fire_at = next_fire_at(draft.schedule, zone(draft.timezone), now)


def pin_grant(
    routine: AbstractRoutine,
    draft: RoutineDraft,
    guard: ToolGuard,
    tool_defs: Iterable[ToolDefinition],
) -> tuple[PreapprovedTool, ...]:
    """Every name checked and pinned; a name held for the same agent keeps its earlier flag."""
    fresh = pin_preapproved_tools(guard, tool_defs, draft.preapproved_tools)
    if routine.agent_id != draft.agent_id:
        return fresh
    held = {tool.name: tool for tool in routine.get_preapproved_tools()}
    return tuple(held.get(tool.name, tool) for tool in fresh)
