from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from django.utils.functional import SimpleLazyObject
from pydantic_ai import Agent
from pydantic_ai.models.test import TestModel

from django_spec_agents.agent.types.agent_deps import AgentDeps
from django_spec_agents.policy.audit.audit_capability import AuditCapability
from django_spec_agents.policy.audit.types.audit_event import AuditEvent
from tests.policy.audit.capturing_audit_logger import CapturingAuditLogger


async def _recorded(deps: Any, *, fails: bool = False) -> AuditEvent:
    """The one event of a run whose tool ran."""
    audit, ran = CapturingAuditLogger(), []

    def ping() -> str:
        """Ping."""
        ran.append(1)
        if fails:
            raise RuntimeError("no")
        return "pong"

    agent: Agent[Any, str] = Agent(TestModel(), tools=[ping], capabilities=[AuditCapability(audit)])
    if fails:
        with pytest.raises(RuntimeError, match="no"):
            await agent.run("go", deps=deps)
    else:
        await agent.run("go", deps=deps)
    assert ran == [1]
    [event] = audit.events
    return event


@pytest.mark.parametrize("fails", [False, True], ids=["succeeds", "fails"])
async def test_a_tool_call_names_the_runs_user_by_primary_key(fails: bool) -> None:
    event = await _recorded(AgentDeps(user=get_user_model()(pk=7, username="ana")), fails=fails)

    assert (event.user_id, event.success) == ("7", not fails)


def _no_session() -> Any:
    raise RuntimeError("no session")


class _NoUserToRead:
    @property
    def user(self) -> Any:
        raise RuntimeError("no user")


class _NoText:
    def __str__(self) -> str:
        raise RuntimeError("no text")


@pytest.mark.parametrize(
    ("deps", "user_id"),
    [
        (None, None),
        (SimpleNamespace(), None),
        (AgentDeps(user=None), None),
        (AgentDeps(user=AnonymousUser()), None),
        (AgentDeps(user="viewer"), None),
        (AgentDeps(user=SimpleNamespace(pk=0)), "0"),
        (AgentDeps(user=SimpleLazyObject(_no_session)), "<unprintable>"),
        (AgentDeps(user=SimpleNamespace(pk=_NoText())), "<unprintable>"),
        (_NoUserToRead(), "<unprintable>"),
    ],
    ids=[
        "no-deps",
        "deps-with-no-user",
        "nobody",
        "anonymous",
        "a-user-with-no-pk",
        "a-key-of-zero",
        "a-lazy-user-that-raises",
        "a-key-with-no-text",
        "deps-that-raise",
    ],
)
async def test_whoever_the_user_is_the_call_runs_and_is_recorded(
    deps: Any, user_id: str | None
) -> None:
    event = await _recorded(deps)

    assert (event.success, event.user_id) == (True, user_id)


async def test_the_user_is_read_once_and_before_the_tool_runs() -> None:
    reads: list[int] = []

    class Counted:
        @property
        def pk(self) -> int:
            reads.append(1)
            return len(reads)

    event = await _recorded(AgentDeps(user=Counted()))

    assert (event.user_id, reads) == ("1", [1])


async def test_a_tool_that_deletes_the_user_is_still_recorded_as_theirs() -> None:
    audit, user = CapturingAuditLogger(), SimpleNamespace(pk=7)

    def close() -> str:
        """Close the account, as a delete leaves the instance."""
        user.pk = None
        return "closed"

    agent: Agent[Any, str] = Agent(
        TestModel(), tools=[close], capabilities=[AuditCapability(audit)]
    )
    await agent.run("go", deps=AgentDeps(user=user))

    assert (user.pk, audit.events[0].user_id) == (None, "7")
