from __future__ import annotations

from collections.abc import Callable
from typing import Any

from asgiref.sync import sync_to_async
from django.http import HttpRequest
from pydantic_ai import ModelRetry, RunContext
from pydantic_ai.tools import Tool, ToolDefinition
from pydantic_ai.toolsets.function import FunctionToolset

from django_spec_agents.skills.create_skill import create_skill
from django_spec_agents.skills.disable_skill import disable_skill
from django_spec_agents.skills.enable_skill import enable_skill
from django_spec_agents.skills.invalid_skill_error import InvalidSkillError
from django_spec_agents.skills.list_visible_skills import list_visible_skills
from django_spec_agents.skills.resolve_skill import resolve_skill
from django_spec_agents.skills.skill_limit_error import SkillLimitError
from django_spec_agents.skills.skill_write_refused_error import SkillWriteRefusedError
from django_spec_agents.skills.types.skill_draft import SkillDraft
from django_spec_agents.skills.types.skill_policy import SkillPolicy
from django_spec_agents.skills.types.skill_scope import SkillScope
from django_spec_agents.skills.update_skill import update_skill
from django_spec_agents.skills.utils import (
    acts_in_a_chain,
    placing,
    scan_skill,
    scope_labels,
)
from django_spec_agents.types.destructive_metadata_key import DESTRUCTIVE_METADATA_KEY
from django_spec_agents.utils import (
    OnWrite,
    call_on_write,
    sync_answer,
)

_GATED = {DESTRUCTIVE_METADATA_KEY: True}

_LIST = (
    "List the skills this user can see, one per name, with whether they may change each. "
    "A skill's body is not listed: load the skill to read it."
)
_CREATE = (
    "Create a skill: a kebab-case name, a one-line description of when to use it, and the "
    "instructions in body. The write may need the user's approval after they read the body. "
    "user_invocable offers it in the user's palette; model_invocable offers it to you."
)
_CREATE_IN_A_SCOPE = (
    f"{_CREATE} Always send scope: personal is for this user alone, shared is for everyone "
    "the project shares skills with. Choose shared only when the user asked for that."
)
_UPDATE = (
    "Replace the description, body and flags of the enabled skill this user reaches by name. "
    "Send the whole skill, not only what changes; a skill cannot be renamed. "
    "It may need the user's approval."
)
_DISABLE = "Turn off the enabled skill this user reaches by name. It may need the user's approval."
_ENABLE = (
    "Turn back on a disabled skill this user can see, by name; where several disabled skills "
    "share the name, the first the policy yields. It may need the user's approval."
)


def build_skill_tools(
    policy: SkillPolicy[Any],
    request: HttpRequest,
    *,
    on_write: OnWrite | None = None,
) -> FunctionToolset[Any]:
    """Build a per-request toolset of `list_skills` and four writes the tool guard gates.

    `on_write`, when given, is called with the saved skill after each create, update, disable
    and enable, in the thread and transaction of the write, so an `on_commit` it registers runs
    once the write commits. A refusal, the cap, a broken draft or an unknown name calls nothing.

    Where the policy is a `SkillPlacing`, `create_skill` takes a `scope` and answers with the one
    the skill got, and `list_skills` adds each skill's. No tool changes the scope of a stored
    skill: that is a person's to do.

    A named agent's run is offered `list_skills` alone: `can_write` is asked about the person only.
    """

    async def list_skills() -> list[dict[str, Any]]:
        return await sync_to_async(_listing, thread_sensitive=True)(policy, request)

    async def create(
        name: str,
        description: str,
        body: str,
        user_invocable: bool = True,
        model_invocable: bool = True,
    ) -> str:
        draft = SkillDraft(name, description, body, user_invocable, model_invocable)
        return await _write(lambda: _created(policy, request, draft, None, on_write))

    async def create_in_a_scope(
        name: str,
        description: str,
        body: str,
        user_invocable: bool = True,
        model_invocable: bool = True,
        scope: SkillScope | None = None,
    ) -> str:
        draft = SkillDraft(name, description, body, user_invocable, model_invocable)
        return await _write(lambda: _created(policy, request, draft, scope, on_write))

    async def update(
        name: str,
        description: str,
        body: str,
        user_invocable: bool = True,
        model_invocable: bool = True,
    ) -> str:
        draft = SkillDraft(name, description, body, user_invocable, model_invocable)
        return await _write(lambda: _on_reached(policy, request, name, "Updated", draft, on_write))

    async def disable(name: str) -> str:
        return await _write(lambda: _on_reached(policy, request, name, "Disabled", None, on_write))

    async def enable(name: str) -> str:
        return await _write(lambda: _enabled(policy, request, name, on_write))

    if placing(policy) is None:
        create_tool = _write_tool(create, "create_skill", _CREATE)
    else:
        create_tool = _write_tool(create_in_a_scope, "create_skill", _CREATE_IN_A_SCOPE)
    return FunctionToolset(
        [
            Tool(list_skills, name="list_skills", description=_LIST),
            create_tool,
            _write_tool(update, "update_skill", _UPDATE),
            _write_tool(disable, "disable_skill", _DISABLE),
            _write_tool(enable, "enable_skill", _ENABLE),
        ],
        id="django-spec-agents-skill-tools",
    )


def _write_tool(function: Callable[..., Any], name: str, description: str) -> Tool[Any]:
    return Tool(
        function, name=name, description=description, metadata=_GATED, prepare=_offer_to_a_person
    )


async def _offer_to_a_person(
    ctx: RunContext[Any], tool_def: ToolDefinition
) -> ToolDefinition | None:
    return None if acts_in_a_chain(ctx.deps) else tool_def


async def _write(write: Callable[[], str]) -> str:
    """Run `write` off the event loop; a broken draft is retried, a refusal or the cap reported."""
    try:
        return await sync_to_async(write, thread_sensitive=True)()
    except (SkillLimitError, SkillWriteRefusedError) as error:
        return str(error)
    except InvalidSkillError as error:
        raise ModelRetry(str(error)) from error


def _listing(policy: SkillPolicy[Any], request: HttpRequest) -> list[dict[str, Any]]:
    skills = [
        skill
        for skill in list_visible_skills(policy, request)
        if scan_skill(policy, skill.name, skill.description, skill.body) is None
    ]
    return [
        {
            "name": skill.name,
            "description": skill.description,
            "user_invocable": skill.user_invocable,
            "model_invocable": skill.model_invocable,
            "writable": sync_answer(policy.can_write(request, skill)),
            **({} if scope is None else {"scope": scope}),
        }
        for skill, scope in zip(skills, scope_labels(policy, request, skills), strict=True)
    ]


def _created(
    policy: SkillPolicy[Any],
    request: HttpRequest,
    draft: SkillDraft,
    scope: SkillScope | None,
    on_write: OnWrite | None,
) -> str:
    skill = create_skill(policy, request, draft, scope=scope)
    call_on_write(on_write, skill)
    [given] = scope_labels(policy, request, [skill])
    if given is None:
        return f"Created the skill {draft.name!r}."
    return f"Created the skill {draft.name!r}. Its scope is {given}."


def _on_reached(
    policy: SkillPolicy[Any],
    request: HttpRequest,
    name: str,
    verb: str,
    draft: SkillDraft | None,
    on_write: OnWrite | None,
) -> str:
    """Update `name` with `draft`, or disable it when there is none."""
    skill = resolve_skill(policy, request, name)
    if skill is None:
        return f"No skill named {name!r} is visible to this user."
    try:
        if draft is None:
            written = disable_skill(policy, request, skill)
        else:
            written = update_skill(policy, request, skill, draft)
    except type(skill).DoesNotExist:
        return _deleted(name)
    call_on_write(on_write, written)
    return f"{verb} the skill {name!r}."


def _enabled(
    policy: SkillPolicy[Any],
    request: HttpRequest,
    name: str,
    on_write: OnWrite | None,
) -> str:
    skill = next((s for s in policy.visible(request) if s.name == name and not s.enabled), None)
    if skill is None:
        return f"No disabled skill named {name!r} is visible to this user."
    try:
        written = enable_skill(policy, request, skill)
    except type(skill).DoesNotExist:
        return _deleted(name)
    call_on_write(on_write, written)
    return f"Enabled the skill {name!r}."


def _deleted(name: str) -> str:
    return f"The skill {name!r} was deleted meanwhile, so nothing changed."
