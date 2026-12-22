from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from asgiref.sync import sync_to_async
from django.contrib.auth.models import User
from django_service_specs import Impersonating
from pydantic_ai import Agent
from pydantic_ai.models.test import TestModel

from django_spec_agents import (
    AgentDeps,
    memory_namespace_for_agent,
    memory_namespace_for_run,
    memory_namespace_for_user,
)
from django_spec_agents.contrib.store.default_memory_store import DefaultMemoryStore
from django_spec_agents.contrib.store.models import StoredMemory

ANA = User(pk=7, username="ana")
CHAIN = (("agent", "triage"), ("user", "7"))


def _acting(user: Any = ANA) -> AgentDeps:
    return AgentDeps(user=user, principal=SimpleNamespace(chain=("bot", user)), chain=CHAIN)


def test_a_named_agents_memory_is_its_own_whoever_it_works_for() -> None:
    assert memory_namespace_for_run(_acting()) == "agent-triage"
    assert memory_namespace_for_run(_acting(User(pk=8))) == "agent-triage"


@pytest.mark.parametrize(
    "deps",
    [
        AgentDeps(user=ANA),
        AgentDeps(user=ANA, principal="staff", chain=(("user", "1"),)),
        SimpleNamespace(user=ANA),
        AgentDeps(user=ANA, principal=Impersonating(ANA, User(pk=8))),
    ],
    ids=["no-chain", "a-person-first", "own-deps-type", "impersonating"],
)
def test_any_other_runs_memory_is_its_users(deps: Any) -> None:
    assert memory_namespace_for_run(deps) == memory_namespace_for_user(ANA) == "u-7"


def test_an_agents_namespace_is_never_a_persons_or_an_anonymous_callers() -> None:
    assert memory_namespace_for_agent("anon") == "agent-anon"
    assert memory_namespace_for_agent("u-7") == "agent-u-7"
    assert memory_namespace_for_agent("a/b").startswith("agent-")
    assert "/" not in memory_namespace_for_agent("a/b")


@pytest.mark.django_db(transaction=True)
async def test_a_named_agents_run_writes_to_its_memory_and_not_the_persons() -> None:
    memory = pytest.importorskip("pydantic_ai_harness.memory")
    capability = memory.Memory(
        DefaultMemoryStore(), namespace=lambda ctx: memory_namespace_for_run(ctx.deps)
    )
    agent = Agent(
        TestModel(call_tools=["write_memory"]), deps_type=AgentDeps, capabilities=[capability]
    )

    await agent.run("remember", deps=_acting())

    rows = await sync_to_async(lambda: list(StoredMemory.objects.values_list(flat=False)))()
    assert rows
    assert all("agent-triage" in str(row) and "u-7" not in str(row) for row in rows)
