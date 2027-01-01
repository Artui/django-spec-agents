from __future__ import annotations

import logging
import secrets
from contextlib import suppress
from functools import partial
from inspect import isawaitable, iscoroutine
from typing import Any

from django.core.exceptions import (
    ImproperlyConfigured,
    ObjectDoesNotExist,
    PermissionDenied,
    ValidationError,
)
from django.db import router, transaction
from django.db.models import F
from django.http import HttpRequest
from django.utils.text import slugify

from django_spec_agents.named_agents.types.max_handle_length import MAX_HANDLE_LENGTH
from django_spec_agents.named_agents.types.named_agent_draft import NamedAgentDraft
from django_spec_agents.policy.charter.read_shown_name import read_shown_name
from django_spec_agents.policy.charter.types.agent_charter import AgentCharter
from django_spec_agents.utils import sync_answer

DRAFTED = ("name", "description", "instructions")

_logger = logging.getLogger(__name__)


def steward_answers(agent: Any) -> bool:
    """Whether the agent has a steward, still active, whom its policy lets answer for it."""
    from django_service_specs import is_deactivated  # noqa: PLC0415 - the [specs] extra

    policy, steward = agent.agent_policy(), agent.steward
    if policy is None or steward is None or is_deactivated(steward):
        return False
    return ask_steward_valid(policy, agent)


def ask_steward_valid(policy: Any, agent: Any) -> bool:
    """What `steward_valid` answers; a server that ran no check still refuses its old name."""
    refuse_old_name(policy, "sponsor_valid", "steward_valid")
    return sync_answer(policy.steward_valid(agent))


def refuse_old_name(owner: Any, old: str, new: str) -> None:
    """Raise `ImproperlyConfigured` when `owner` still has `old`, which nothing calls any more."""
    if hasattr(owner, old):
        raise ImproperlyConfigured(
            f"{type(owner).__name__}.{old} is called {new} now, and would not be asked. Rename it."
        )


def require_steward(agent: Any) -> None:
    """Raise `ValidationError` on `enabled`, code `needs_steward`, when nobody answers for it."""
    if not steward_answers(agent):
        message = "Name a steward who may answer for this agent to enable it."
        raise ValidationError({"enabled": ValidationError(message, code="needs_steward")})


def _require_sync(answer: Any, asynchronous: str) -> Any:
    """`answer`, unless it is an awaitable, which nothing here would wait for."""
    if not isawaitable(answer):
        return answer
    if iscoroutine(answer):
        answer.close()
    raise ImproperlyConfigured(asynchronous)


def pause_agents(rows: Any, reason: str) -> int:
    """Disable those of `rows` still enabled, so a reason already there stays."""
    return rows.filter(enabled=True).update(enabled=False, paused_reason=reason)


def written_agents(model: Any) -> Any:
    """The model's rows where they are written: a replica behind would answer for an old state."""
    return model._default_manager.using(router.db_for_write(model))


def scan_instructions(agent: Any) -> str | None:
    """Why the policy's `NamedAgentScanning` scanner flags `agent.instructions`, else `None`."""
    scanner, text = getattr(agent.agent_policy(), "scanner", None), _own_instructions(agent)
    if scanner is None or not text:
        return None
    result = _require_sync(
        scanner.scan(text, source=f"agent:{agent.handle}:instructions"),
        f"The scanner of {type(agent)._meta.label}'s policy answers asynchronously, so nothing "
        "was scanned. Give it a scan() that is not async.",
    )
    return str(result.summary()) if result.flagged else None


def _own_instructions(agent: Any) -> str:
    """A model that declares its own `instructions` may hold something else there, or nothing."""
    text = agent.instructions
    return text.strip() if isinstance(text, str) else ""


def _instructions_for_run(agent: Any) -> str:
    text = _own_instructions(agent)
    if not text:
        return ""
    flagged = scan_instructions(agent)
    if flagged is not None:
        _logger.warning(
            "The instructions of the named agent %r are left out of its run: the scanner flagged "
            "them: %s",
            agent.handle,
            flagged,
        )
        return ""
    return f"{agent.instructions_intro()}\n\n{text}".strip()


def charter_of(model: Any, handle: str) -> AgentCharter:
    """The charter of the agent `handle`, as its row has it now."""
    agent = written_agents(model).get(handle=handle)
    return AgentCharter(
        handle=handle,
        tools=frozenset(agent.charter_tools),
        run_usd=agent.charter_run_usd,
        day_usd=agent.charter_day_usd,
        store=model.spend_store(),
        settle=partial(settle_duty, model, handle),
        instructions=_instructions_for_run(agent),
        shown_name=read_shown_name(handle, lambda: agent.shown_name()),
    )


def settle_duty(model: Any, handle: str, reason: str | None, stop: bool) -> None:
    """Count how a standing duty ended, `None` for well, and disable an agent that failed out."""
    rows = written_agents(model).filter(handle=handle)
    if reason is None:
        rows.update(charter_failures=0)
    elif stop:
        pause_agents(rows, f"Its own work was stopped: {reason}")
    else:
        rows.update(charter_failures=F("charter_failures") + 1)
        spent = rows.filter(charter_failures__gte=F("charter_max_failures"))
        pause_agents(spent, f"Its own work failed too often in a row: {reason}")


def write_policy(model: Any) -> Any:
    """The model's policy, which every write asks."""
    policy = model.agent_policy()
    if policy is None:
        raise ImproperlyConfigured(
            f"{model._meta.label} has no agent_policy(), so nobody can be let write an agent."
        )
    return policy


def require_write(policy: Any, request: HttpRequest, agent: Any) -> None:
    """Raise `PermissionDenied` unless the policy's `can_write` admits `agent`."""
    if not sync_answer(policy.can_write(request, agent)):
        raise PermissionDenied("This agent may not be written by this caller.")


def may_set_limits(policy: Any, request: HttpRequest, agent: Any) -> bool:
    """What the policy's `NamedAgentLimiting` hook answers; `False` without it."""
    ask = getattr(policy, "can_set_limits", None)
    return callable(ask) and bool(sync_answer(ask(request, agent)))


def lock_agent(agent: Any, using: str) -> Any:
    """The stored row of `agent`, locked until the transaction ends; raises when it is gone."""
    stored = agent._locked_row(using)
    if stored is None:
        raise type(agent).DoesNotExist("The named agent is gone.")
    return stored


def new_agent(model: Any, policy: Any, request: HttpRequest) -> Any:
    """What the policy's `NamedAgentCreating` hook starts a new agent from, else a refusal."""
    make, label = getattr(policy, "new_agent", None), model._meta.label
    agent = None
    if callable(make):
        agent = _require_sync(
            make(request), f"The new_agent() of {label}'s policy is async. Make it a plain def."
        )
    if agent is None:
        raise PermissionDenied("This caller may not create a named agent.")
    if not isinstance(agent, model) or not agent._state.adding:
        raise ImproperlyConfigured(f"new_agent() must return an unsaved {label}.")
    return agent


def provision(policy: Any, request: HttpRequest, agent: Any) -> None:
    """Have the policy's `NamedAgentProvisioning` hook, where it has one, make the account."""
    make = getattr(policy, "provision", None)
    if callable(make):
        _require_sync(
            make(request, agent),
            f"The provision() of {type(agent)._meta.label}'s policy is async, so it made no "
            "account. Make it a plain def.",
        )


def require_principal(agent: Any) -> None:
    """Raise `ImproperlyConfigured` when `agent` has no account that may act."""
    from django_service_specs import is_deactivated  # noqa: PLC0415 - the [specs] extra

    label, identities, principal = type(agent)._meta.label, agent.identity_resolver(), None
    if identities is not None:
        with suppress(ObjectDoesNotExist):
            principal = _require_sync(
                identities.principal_for(agent),
                f"The principal_for() behind {label} is async. Make it a plain def.",
            )
    if principal is None or is_deactivated(principal):
        raise ImproperlyConfigured(
            f"The new {label} was not saved, since it could not run: its identity_key "
            f"{agent.identity_key!r} leads to no account that may act. Have the policy's "
            "provision(request, agent) make one and set identity_key, or its new_agent(request) "
            "name one that exists."
        )


def claim_handle(agent: Any, using: str) -> None:
    """Keep the host's handle, if free, or make one, long enough not to repeat a deleted agent's."""
    rows = type(agent)._base_manager.using(using)
    if agent.handle:
        if rows.filter(handle=agent.handle).exists():
            raise ValidationError({"handle": f"Another agent has the handle {agent.handle!r}."})
        return
    stem, size = slugify(agent.name or "") or "agent", 6
    while not agent.handle or rows.filter(handle=agent.handle).exists():
        ending = secrets.token_hex(size)
        kept = stem[: MAX_HANDLE_LENGTH - len(ending) - 1].rstrip("-_")
        agent.handle = f"{kept}-{ending}"
        size += 1


def drafted_fields(agent: Any) -> list[str]:
    """Those of `DRAFTED` that are fields of the model, since a host may leave each out."""
    fields = {field.name for field in agent._meta.concrete_fields}
    return [field for field in DRAFTED if field in fields]


def apply_draft(agent: Any, draft: NamedAgentDraft) -> None:
    """Copy `draft` onto `agent`, unsaved, refusing a text that its model has no field for."""
    texts = (" ".join(draft.name.split()), draft.description.strip(), draft.instructions.strip())
    held = drafted_fields(agent)
    for field, text in zip(DRAFTED, texts, strict=True):
        if field in held:
            setattr(agent, field, text)
        elif text:
            raise ValidationError({field: f"An agent has no {field} here."})


def require_valid(agent: Any, *fields: str) -> None:
    """Raise `ValidationError`, by field, when one of `fields` breaks the model's own rules."""
    agent.clean_fields(exclude={field.name for field in agent._meta.fields} - set(fields))


def require_unflagged(agent: Any) -> None:
    """Raise `ValidationError` when the policy's scanner flags the agent's instructions."""
    flagged = scan_instructions(agent)
    if flagged is not None:
        raise ValidationError(
            {"instructions": f"The content scanner refused these instructions: {flagged}"}
        )


def record_write(policy: Any, request: HttpRequest, agent: Any, change: str, using: str) -> None:
    """Call the policy's `NamedAgentRecording` hook once the transaction on `using` commits."""
    hook = getattr(policy, "after_write", None)
    if not callable(hook):
        return

    # A function, not a partial: Django before 6.1 logs a failed call by its `__qualname__`.
    def after_write() -> None:
        _require_sync(
            hook(request, agent, change),
            f"The after_write() of {type(agent)._meta.label}'s policy is async, so it recorded "
            "nothing. Make it a plain def.",
        )

    transaction.on_commit(after_write, using=using, robust=True)
