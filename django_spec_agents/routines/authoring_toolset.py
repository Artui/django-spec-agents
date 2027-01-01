from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Annotated, Any, Literal, NoReturn

from asgiref.sync import sync_to_async
from django.http import HttpRequest
from django.utils.dates import WEEKDAYS
from pydantic import ConfigDict, with_config
from pydantic_ai import ModelRetry, RunContext
from pydantic_ai.exceptions import ApprovalRequired
from pydantic_ai.messages import ModelResponse, ToolCallPart
from pydantic_ai.tools import Tool, ToolDefinition
from pydantic_ai.toolsets.function import FunctionToolset
from typing_extensions import TypedDict

from django_spec_agents.named_agents.utils import written_agents
from django_spec_agents.policy.guard.tool_guard import ToolGuard
from django_spec_agents.routines.abstract_routine import AbstractRoutine
from django_spec_agents.routines.create_routine import create_routine
from django_spec_agents.routines.invalid_routine_error import InvalidRoutineError
from django_spec_agents.routines.list_routines import list_routines
from django_spec_agents.routines.parse_schedule import parse_schedule
from django_spec_agents.routines.pause_routine import pause_routine
from django_spec_agents.routines.require_write import require_write
from django_spec_agents.routines.routine_write_refused_error import RoutineWriteRefusedError
from django_spec_agents.routines.types.interval_schedule import IntervalSchedule
from django_spec_agents.routines.types.preapproved_tool import PreapprovedTool
from django_spec_agents.routines.types.routine_authoring_tools import ROUTINE_AUTHORING_TOOLS
from django_spec_agents.routines.types.routine_card import RoutineCard
from django_spec_agents.routines.types.routine_draft import RoutineDraft
from django_spec_agents.routines.types.routine_policy import RoutinePolicy
from django_spec_agents.routines.types.schedule import Schedule
from django_spec_agents.routines.update_routine import update_routine
from django_spec_agents.routines.utils import clean_draft, pin_grant, require_user
from django_spec_agents.types.self_gated_metadata_key import SELF_GATED_METADATA_KEY
from django_spec_agents.types.x_confirm_key import X_CONFIRM_KEY
from django_spec_agents.utils import OnWrite, call_on_write

_SELF_GATED = {SELF_GATED_METADATA_KEY: True}
_CREATE_DEFAULTS: dict[str, Any] = {"preapproved_tools": None}
_UPDATE_DEFAULTS: dict[str, Any] = {"preapproved_tools": None, "enabled": True}
_EDITED = (
    "The arguments changed when the user approved, so the card did not show them. Nothing was "
    "written: call the tool again with these arguments, and the user approves a fresh card."
)
_WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")

_LIST = (
    "List this user's routines: the prompts that run on a schedule as them, with each one's "
    "id, agent, schedule, timezone, whether it is enabled and the tools it may call unasked. "
    "actor is the named agent one runs as; a standing_duty runs as that agent alone."
)
_SCHEDULE = (
    " schedule is {kind: 'weekly', weekdays: [0-6, Monday is 0], at: 'HH:MM'} or "
    "{kind: 'interval', every_hours: N}; timezone is an IANA name such as 'Europe/Paris'. "
    "preapproved_tools names tools of yours a firing may call without asking; any other "
    "tool that needs approval parks the firing until the user answers."
)
_CREATE = (
    "Create a routine for this user: a short name and the prompt to run on this agent on a "
    "schedule." + _SCHEDULE + " The user approves it on a card that shows all of it."
)
_UPDATE = (
    "Replace a routine of this user's, by id from list_routines: send the whole routine, not "
    "only what changes; enabled=true resumes a paused one." + _SCHEDULE + " The user approves "
    "it on a card."
)
_PAUSE = "Pause a routine of this user's, by id, until an update enables it. The user approves."


class _WeekdaySchema:
    """Names the days, in the language active when the toolset is built, and validates nothing.

    `type` is on each option: on the items, it leaves Gemini's schemas a `oneOf` it refuses."""

    def __get_pydantic_json_schema__(self, _core_schema: Any, _handler: Any) -> dict[str, Any]:
        days = [
            {"const": day, "title": str(name), "type": "integer"} for day, name in WEEKDAYS.items()
        ]
        return {"oneOf": days}


@with_config(ConfigDict(title="WeeklySchedule"))
class _WeeklyArg(TypedDict):
    kind: Literal["weekly"]
    weekdays: list[Annotated[int, _WeekdaySchema()]]
    at: str


@with_config(ConfigDict(title="IntervalSchedule"))
class _IntervalArg(TypedDict):
    kind: Literal["interval"]
    every_hours: int


_ScheduleArg = _WeeklyArg | _IntervalArg


def authoring_toolset(
    policy: RoutinePolicy[Any],
    request: HttpRequest,
    *,
    agent_id: str,
    guard: ToolGuard,
    on_write: OnWrite | None = None,
    card_text: Callable[[RoutineCard], str] | None = None,
) -> FunctionToolset[Any]:
    """The routine tools for a run on the agent `agent_id`, as the user `request` carries.

    `list_routines` lists the caller's own routines and the standing duties they may see.
    `create_routine`, `update_routine` and `pause_routine` always ask first, whatever `guard`
    exempts or requires: each is marked with `SELF_GATED_METADATA_KEY` and raises `ApprovalRequired`
    with an `x-confirm` card that names whom the routine runs as, its prompt, schedule, timezone and
    every pre-approved tool, a destructive one named as such. `GrantedApprovals` and
    `ReviewedApprovals` leave them to the person (`NEVER_AUTO_APPROVED`); a project's own
    `HandleDeferredToolCalls` must too. An approval that edits the arguments writes nothing: the
    model is told to call again, so the edited routine gets a card of its own. The requester of a
    created routine is always the caller, its agent always `agent_id`, and an update or a pause
    reaches only a routine `list_routines` lists; every write still goes through
    `may_write_routine`. Each granted name is pinned through `guard` against the run's own tools,
    client tools and these four left out. Compose it into a browser run only: a routine's firing
    hides these tools, and a headless run has nobody to show the card to. `on_write`, when given, is
    called with the saved routine after each approved create, update and pause, in the thread and
    transaction of the write, so an `on_commit` it registers runs once the write commits; nothing
    else calls it. `card_text`, when given, words those cards instead: it is called with a
    `RoutineCard` once per card, off the event loop, and returns the text as a plain `str`. It is
    synchronous and may query. The card is all the person consents to, so it should still say what
    the default says. When it raises, or returns anything but a non-empty `str`, the call fails with
    a `RuntimeError`: nobody is asked and nothing is written.
    """

    async def list_tool() -> list[dict[str, Any]]:
        routines = await sync_to_async(list_routines, thread_sensitive=True)(policy, request)
        return [_listed(routine) for routine in routines]

    async def create(
        ctx: RunContext[Any],
        name: str,
        prompt: str,
        schedule: _ScheduleArg,
        timezone: str,
        preapproved_tools: list[str] | None = None,
    ) -> str:
        draft = _draft(name, agent_id, prompt, schedule, timezone, preapproved_tools, True)
        defs = _grantable(ctx)
        args: dict[str, Any] = {"name": name, "prompt": prompt, "schedule": schedule}
        args |= {"timezone": timezone, "preapproved_tools": preapproved_tools}

        def write() -> str:
            if ctx.tool_call_approved and _edited(ctx, _CREATE_DEFAULTS, args):
                return _EDITED
            if not ctx.tool_call_approved:
                cleaned = clean_draft(draft)
                planned = policy.new_routine(request)
                planned.requester = require_user(request)
                grant = pin_grant(planned, cleaned, guard, defs)
                verb = f"Create the routine {cleaned.name!r}"
                text = _default_text(verb, planned, cleaned, grant)
                _ask(card_text, RoutineCard("create", planned, cleaned, grant, text))
            routine = create_routine(policy, request, draft, guard=guard, tool_defs=defs)
            call_on_write(on_write, routine)
            return f"Created the routine {routine.name!r}, id {routine.pk}."

        return await _run(write)

    async def update(
        ctx: RunContext[Any],
        routine_id: str,
        name: str,
        prompt: str,
        schedule: _ScheduleArg,
        timezone: str,
        preapproved_tools: list[str] | None = None,
        enabled: bool = True,
    ) -> str:
        draft = _draft(name, agent_id, prompt, schedule, timezone, preapproved_tools, enabled)
        defs = _grantable(ctx)
        args: dict[str, Any] = {"routine_id": routine_id, "name": name, "prompt": prompt}
        args |= {"schedule": schedule, "timezone": timezone, "enabled": enabled}
        args["preapproved_tools"] = preapproved_tools

        def write() -> str:
            if ctx.tool_call_approved and _edited(ctx, _UPDATE_DEFAULTS, args):
                return _EDITED
            routine = _own(policy, request, routine_id)
            if routine.agent_id != agent_id:
                return (
                    f"The routine {routine_id} runs on the agent {routine.agent_id!r}; edit it "
                    "from a conversation with that agent."
                )
            if not ctx.tool_call_approved:
                require_write(policy, request, routine)
                cleaned = clean_draft(draft)
                grant = pin_grant(routine, cleaned, guard, defs)
                verb = f"Update the routine {routine.name!r} (id {routine.pk})"
                text = _default_text(verb, routine, cleaned, grant)
                _ask(card_text, RoutineCard("update", routine, cleaned, grant, text))
            call_on_write(
                on_write,
                update_routine(policy, request, routine, draft, guard=guard, tool_defs=defs),
            )
            return f"Updated the routine {routine.name!r}, id {routine.pk}."

        return await _run(write)

    async def pause(ctx: RunContext[Any], routine_id: str) -> str:
        def write() -> str:
            if ctx.tool_call_approved and _edited(ctx, {}, {"routine_id": routine_id}):
                return _EDITED
            routine = _own(policy, request, routine_id)
            if not ctx.tool_call_approved:
                require_write(policy, request, routine)
                text = (
                    f"Pause the routine {routine.name!r} (id {routine.pk}), which runs as "
                    f"{_who(routine)} on the agent {routine.agent_id!r}?"
                )
                _ask(card_text, RoutineCard("pause", routine, None, None, text))
            call_on_write(on_write, pause_routine(policy, request, routine))
            return f"Paused the routine {routine.name!r}, id {routine.pk}."

        return await _run(write)

    return FunctionToolset(
        [
            Tool(list_tool, name="list_routines", description=_LIST),
            Tool(create, name="create_routine", description=_CREATE, metadata=_SELF_GATED),
            Tool(update, name="update_routine", description=_UPDATE, metadata=_SELF_GATED),
            Tool(pause, name="pause_routine", description=_PAUSE, metadata=_SELF_GATED),
        ],
        id="django-spec-agents-routine-tools",
    )


class _NotYours(Exception):
    """No routine of the caller's has the id the model sent."""


async def _run(write: Callable[[], str]) -> str:
    """Run `write` off the event loop; a broken draft is retried, a refusal reported."""
    try:
        return await sync_to_async(write, thread_sensitive=True)()
    except (_NotYours, RoutineWriteRefusedError) as error:
        return str(error)
    except InvalidRoutineError as error:
        raise ModelRetry(str(error)) from error


def _draft(
    name: str,
    agent_id: str,
    prompt: str,
    schedule: _ScheduleArg,
    timezone: str,
    preapproved_tools: list[str] | None,
    enabled: bool,
) -> RoutineDraft:
    """The draft the model's arguments describe; a schedule outside the vocabulary is retried."""
    try:
        parsed = parse_schedule(dict(schedule))
    except InvalidRoutineError as error:
        raise ModelRetry(str(error)) from error
    return RoutineDraft(
        name, agent_id, prompt, parsed, timezone, tuple(preapproved_tools or ()), enabled
    )


def _edited(ctx: RunContext[Any], defaults: dict[str, Any], args: dict[str, Any]) -> bool:
    """Whether the approved call's arguments differ from those its card was raised for."""
    shown = next(
        (
            part.args_as_dict()
            for message in ctx.messages
            if isinstance(message, ModelResponse)
            for part in message.parts
            if isinstance(part, ToolCallPart) and part.tool_call_id == ctx.tool_call_id
        ),
        None,
    )
    return shown is None or {**defaults, **shown} != {**defaults, **args}


def _grantable(ctx: RunContext[Any]) -> list[ToolDefinition]:
    """The run's tools a firing could call: not the client's, and not these four."""
    manager = ctx.tool_manager
    defs = manager.tool_defs if manager is not None else []
    return [
        tool_def
        for tool_def in defs
        if tool_def.kind != "external" and tool_def.name not in ROUTINE_AUTHORING_TOOLS
    ]


def _own(policy: RoutinePolicy[Any], request: HttpRequest, routine_id: str) -> AbstractRoutine:
    """The routine `list_routines` shows with `routine_id`, or `_NotYours` for any other id."""
    for routine in list_routines(policy, request):
        if str(routine.pk) == str(routine_id):
            return routine
    raise _NotYours(f"This user has no routine with the id {routine_id}.")


def _default_text(
    verb: str, routine: AbstractRoutine, draft: RoutineDraft, grant: Iterable[PreapprovedTool]
) -> str:
    """The card of a create or an update, naming everything the routine will do."""
    granted = [f"{t.name} (destructive, runs unasked)" if t.destructive else t.name for t in grant]
    return (
        f"{verb}, run as {_who(routine)} on the agent {draft.agent_id!r}?\n"
        f"Prompt: {draft.prompt}\n"
        f"Schedule: {_schedule_text(draft.schedule)}, {draft.timezone}\n"
        f"Pre-approved tools: {', '.join(granted) if granted else 'none'}\n"
        f"Enabled: {'yes' if draft.enabled else 'no'}"
    )


def _ask(card_text: Callable[[RoutineCard], str] | None, card: RoutineCard) -> NoReturn:
    """Ask with a card, or fail: a hook's own `ApprovalRequired` would ask with no text at all."""
    text = card.default_text
    if card_text is not None:
        try:
            text = card_text(card)
        except Exception as error:
            raise RuntimeError(f"card_text failed on the {card.operation} card.") from error
    if not isinstance(text, str) or not text.strip():
        raise RuntimeError(
            f"card_text worded no {card.operation} card: it must return a non-empty str, and "
            f"returned the {type(text).__name__} {text!r}."
        )
    raise ApprovalRequired(metadata={X_CONFIRM_KEY: text})


def _who(routine: AbstractRoutine) -> str:
    """Whom it runs as, naming every link: the person approves the agent as well."""
    person = None if routine.requester is None else routine.requester.get_username()
    if not routine.actor:
        return str(person)
    whom = "on its own" if person is None else f"for {person}"
    return f"the named agent {_actor_name(routine)}, {whom},"


def _actor_name(routine: AbstractRoutine) -> str:
    """The name of the agent it runs as, which a person wrote, and always its handle."""
    agents, handle = routine.named_agent_model(), routine.actor
    agent = None if agents is None else written_agents(agents).filter(handle=handle).first()
    name = handle if agent is None else str(agent.shown_name())
    return repr(handle) if name == handle else f"{name!r} ({handle!r})"


def _schedule_text(schedule: Schedule) -> str:
    if isinstance(schedule, IntervalSchedule):
        return f"every {schedule.every_hours} hours"
    days = ", ".join(_WEEKDAYS[day] for day in sorted(schedule.weekdays))
    return f"every {days} at {schedule.at:%H:%M}"


def _listed(routine: AbstractRoutine) -> dict[str, Any]:
    return {
        "id": str(routine.pk),
        "name": routine.name,
        "agent_id": routine.agent_id,
        "actor": routine.actor,
        "standing_duty": routine.requester_id is None,
        "prompt": routine.prompt,
        "schedule": routine.schedule,
        "timezone": routine.timezone,
        "enabled": routine.enabled,
        "paused_reason": routine.paused_reason,
        "next_fire_at": routine.next_fire_at.isoformat() if routine.next_fire_at else None,
        "preapproved_tools": routine.preapproved_tools,
    }
