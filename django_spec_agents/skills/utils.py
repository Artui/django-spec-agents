from __future__ import annotations

import json
import re
from dataclasses import replace
from inspect import iscoroutinefunction
from typing import Any, cast, get_args

from django.db import IntegrityError, transaction
from django.http import HttpRequest

from django_spec_agents.skills.abstract_skill import AbstractSkill
from django_spec_agents.skills.invalid_skill_error import InvalidSkillError
from django_spec_agents.skills.list_visible_skills import list_visible_skills
from django_spec_agents.skills.skill_limit_error import SkillLimitError
from django_spec_agents.skills.skill_write_refused_error import SkillWriteRefusedError
from django_spec_agents.skills.types.max_skill_body_length import MAX_SKILL_BODY_LENGTH
from django_spec_agents.skills.types.max_skill_description_length import (
    MAX_SKILL_DESCRIPTION_LENGTH,
)
from django_spec_agents.skills.types.max_skill_name_length import MAX_SKILL_NAME_LENGTH
from django_spec_agents.skills.types.max_visible_skills import MAX_VISIBLE_SKILLS
from django_spec_agents.skills.types.skill_draft import SkillDraft
from django_spec_agents.skills.types.skill_placing import SkillPlacing
from django_spec_agents.skills.types.skill_policy import SkillPolicy
from django_spec_agents.skills.types.skill_scope import SkillScope
from django_spec_agents.skills.types.skill_t import SkillT
from django_spec_agents.utils import is_unawaited, log_async_hook, sync_answer

_KEBAB_CASE = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
_PLAIN_INDICATORS = tuple("|>[]{}&*!%@`'\"#,?:-")


def acts_in_a_chain(deps: Any) -> bool:
    """Whether a run with `deps` acts as a named agent, whom no `SkillPolicy` is asked about."""
    principal = getattr(deps, "principal", None)
    return bool(getattr(deps, "chain", ()) or getattr(principal, "chain", ()))


def strip_blank_edges(text: str) -> str:
    """Join `text`'s lines with LF, minus blank leading and trailing lines, as the harness reads."""
    lines = text.splitlines()
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()
    return "\n".join(lines)


def split_frontmatter(text: str) -> tuple[list[str], str]:
    """A `SKILL.md`'s frontmatter lines and its body; raises `InvalidSkillError` without them."""
    lines = text.splitlines()
    if not lines or lines[0] != "---":
        raise InvalidSkillError("A SKILL.md starts with a `---` frontmatter line.")
    closing = next((index for index, line in enumerate(lines[1:], start=1) if line == "---"), None)
    if closing is None:
        raise InvalidSkillError("The SKILL.md frontmatter has no closing `---` line.")
    return lines[1:closing], strip_blank_edges("\n".join(lines[closing + 1 :]))


def read_scalar(key: str, raw: str, *, field: str | None = None) -> str:
    """One frontmatter value: a JSON-style double-quoted, a single-quoted or a plain scalar."""
    if raw.startswith('"'):
        try:
            value = json.loads(raw)
        except ValueError as error:
            raise InvalidSkillError(
                f"The {key!r} value is not a closed quoted string.", field=field
            ) from error
        return value
    if raw.startswith("'") and raw.endswith("'") and len(raw) > 1:
        inner = raw[1:-1]
        if "'" in inner.replace("''", ""):
            raise InvalidSkillError(
                f"The {key!r} value has an unescaped single quote.", field=field
            )
        return inner.replace("''", "'")
    if not raw or raw.startswith(_PLAIN_INDICATORS) or ": " in raw or " #" in raw:
        raise InvalidSkillError(
            f"The {key!r} value needs quotes: SKILL.md import reads one-line scalars only.",
            field=field,
        )
    return raw


def read_flag(key: str, raw: str, *, field: str | None = None) -> bool:
    """A YAML 1.2 boolean, the only spellings the harness accepts for a flag."""
    value = read_scalar(key, raw, field=field).lower()
    if value not in ("true", "false"):
        raise InvalidSkillError(f"The {key!r} value must be true or false.", field=field)
    return value == "true"


def clean_draft(draft: SkillDraft) -> SkillDraft:
    """`draft` normalized as the harness loads it; raises `InvalidSkillError` on a broken rule."""
    cleaned = replace(
        draft, description=draft.description.strip(), body=strip_blank_edges(draft.body)
    )
    if len(cleaned.name) > MAX_SKILL_NAME_LENGTH or not _KEBAB_CASE.fullmatch(cleaned.name):
        raise InvalidSkillError(
            f"Skill name {cleaned.name!r} must be kebab-case: lowercase ASCII letters and digits "
            f"in words joined by single hyphens, at most {MAX_SKILL_NAME_LENGTH} characters.",
            field="name",
        )
    if not cleaned.description:
        raise InvalidSkillError("A skill needs a description.", field="description")
    if len(cleaned.description) > MAX_SKILL_DESCRIPTION_LENGTH:
        raise InvalidSkillError(
            f"A skill description is at most {MAX_SKILL_DESCRIPTION_LENGTH} characters.",
            field="description",
        )
    if not cleaned.body:
        raise InvalidSkillError("A skill needs a body.", field="body")
    if len(cleaned.body) > MAX_SKILL_BODY_LENGTH:
        raise InvalidSkillError(
            f"A skill body is at most {MAX_SKILL_BODY_LENGTH} characters.", field="body"
        )
    return cleaned


def _unchecked_name(name: str) -> InvalidSkillError:
    return InvalidSkillError(
        f"Whether the name {name!r} is free cannot be checked here.", field="name"
    )


def require_unreserved(policy: SkillPolicy[SkillT], request: HttpRequest, name: str) -> None:
    """Raise `InvalidSkillError` when `policy` reserves `name` through `ReservedSkillNames`."""
    reserved_names = getattr(policy, "reserved_names", None)
    if not callable(reserved_names):
        return
    reserved = reserved_names(request)
    if is_unawaited(policy, "reserved_names", reserved):
        raise _unchecked_name(name)
    if name in reserved:
        raise InvalidSkillError(
            f"The skill name {name!r} is taken by a built-in skill; choose another name.",
            field="name",
        )


def scan_skill(
    policy: SkillPolicy[SkillT], name: str, description: str, body: str
) -> tuple[str, str] | None:
    """The first field the policy's `SkillScanning` scanner flags and its summary, or `None`."""
    scanner = getattr(policy, "scanner", None)
    if scanner is None:
        return None
    for field, text in (("description", description), ("body", body)):
        result = scanner.scan(text, source=f"skill:{name}:{field}")
        if is_unawaited(scanner, "scan", result):
            return field, "it gave no answer"
        if result.flagged:
            return field, result.summary()
    return None


def require_unflagged(policy: SkillPolicy[SkillT], draft: SkillDraft) -> None:
    """Raise `InvalidSkillError` naming the field when the policy's scanner flags `draft`."""
    flagged = scan_skill(policy, draft.name, draft.description, draft.body)
    if flagged is not None:
        field, summary = flagged
        raise InvalidSkillError(
            f"The skill {field} was refused by the content scanner: {summary}.", field=field
        )


def require_write(policy: SkillPolicy[SkillT], request: HttpRequest, skill: SkillT) -> None:
    """Raise `SkillWriteRefusedError` unless the policy's `can_write` admits `skill`."""
    if not sync_answer(policy.can_write(request, skill)):
        raise SkillWriteRefusedError("This skill may not be written by this caller.")


def require_room(policy: SkillPolicy[SkillT], request: HttpRequest) -> None:
    """Raise `SkillLimitError` when the caller already sees `MAX_VISIBLE_SKILLS` enabled skills."""
    if len(list_visible_skills(policy, request)) >= MAX_VISIBLE_SKILLS:
        raise SkillLimitError(f"A caller sees at most {MAX_VISIBLE_SKILLS} enabled skills.")


def lock_skill(skill: SkillT, using: str) -> SkillT:
    """The stored row of `skill`, locked until the transaction ends; raises when it is gone."""
    rows = type(skill)._base_manager.using(using).select_for_update()
    stored = rows.filter(pk=skill.pk).first()
    if stored is None:
        raise type(skill).DoesNotExist("The skill is gone.")
    return stored


def placing(policy: SkillPolicy[SkillT]) -> SkillPlacing[SkillT] | None:
    """`policy` when it can place a skill; a hook that is `None` or async cannot."""
    for name in ("scope", "place"):
        hook = getattr(policy, name, None)
        if not callable(hook):
            return None
        if iscoroutinefunction(hook):
            log_async_hook(policy, name)
            return None
    return cast("SkillPlacing[SkillT]", policy)


def _unplaceable() -> InvalidSkillError:
    return InvalidSkillError("The scope of a skill cannot be chosen here.", field="scope")


def in_scope(
    policy: SkillPolicy[SkillT], request: HttpRequest, skill: SkillT, scope: SkillScope
) -> bool:
    """Whether `policy` says `skill` is in `scope`; `False` when it labels nothing."""
    ask = getattr(policy, "scope", None)
    if not callable(ask):
        return False
    answer = ask(request, skill)
    if is_unawaited(policy, "scope", answer):
        raise _unplaceable()
    return answer == scope


def scope_labels(
    policy: SkillPolicy[SkillT], request: HttpRequest, skills: list[SkillT]
) -> list[SkillScope | None]:
    """Each skill's scope where `policy` has `scope` and `place`, or `None` with none to tell."""
    ask = getattr(policy, "scope", None)
    if not callable(ask) or not callable(getattr(policy, "place", None)):
        return [None] * len(skills)
    if iscoroutinefunction(ask):
        log_async_hook(policy, "scope")
        return [None] * len(skills)
    answers = [ask(request, skill) for skill in skills]
    return [None if is_unawaited(policy, "scope", answer) else answer for answer in answers]


def place_skill(
    policy: SkillPolicy[SkillT], request: HttpRequest, skill: SkillT, scope: SkillScope
) -> None:
    """Have `policy` put the unsaved `skill` in `scope`; one that cannot is a refusal."""
    is_async = iscoroutinefunction(getattr(policy, "place", None))
    placer = cast("SkillPlacing[SkillT]", policy) if is_async else placing(policy)
    if placer is None:
        refused = not in_scope(policy, request, skill, scope)
    else:
        refused = is_unawaited(policy, "place", placer.place(request, skill, scope))
    if refused:
        raise _unplaceable()


def require_scope(scope: str) -> None:
    """Raise `InvalidSkillError` unless `scope` is one of the two there are."""
    if scope not in get_args(SkillScope):
        raise InvalidSkillError("The scope is personal or shared.", field="scope")


def require_free_name(policy: SkillPolicy[SkillT], request: HttpRequest, skill: SkillT) -> None:
    """Raise `InvalidSkillError` when the policy's `SkillNaming` hook says the name is taken."""
    name_taken = getattr(policy, "name_taken", None)
    if not callable(name_taken):
        return
    taken = name_taken(request, skill)
    if is_unawaited(policy, "name_taken", taken):
        raise _unchecked_name(skill.name)
    if taken:
        raise InvalidSkillError(
            f"Another skill in the same scope is already named {skill.name!r}.", field="name"
        )


def save_named(
    policy: SkillPolicy[SkillT], request: HttpRequest, skill: SkillT, using: str
) -> SkillT:
    """Save `skill` in a savepoint; a constraint's refusal asks `require_free_name` again."""
    try:
        with transaction.atomic(using=using):
            skill.save(using=using)
    except IntegrityError:
        require_free_name(policy, request, skill)
        raise
    return skill


def apply_draft(skill: AbstractSkill, draft: SkillDraft) -> None:
    """Copy a cleaned `draft`'s fields onto `skill`, unsaved."""
    skill.name = draft.name
    skill.description = draft.description
    skill.body = draft.body
    skill.user_invocable = draft.user_invocable
    skill.model_invocable = draft.model_invocable
