from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest
from asgiref.sync import sync_to_async
from django.contrib.auth.models import User
from django.core.exceptions import ImproperlyConfigured
from django_service_specs import ActingFor, PrincipalResolvers, PrincipalUnavailable

from django_spec_agents import AgentDeps
from django_spec_agents.child_sessions.act_as_stored_chain import act_as_stored_chain
from django_spec_agents.child_sessions.acting_chain import ActingChain
from django_spec_agents.child_sessions.first_run import FIRST_RUN
from django_spec_agents.contrib.store.default_inbound_queue import DefaultInboundQueue
from django_spec_agents.named_agents.named_agent_principals import named_agent_principals
from django_spec_agents.persistence.types.child_lineage_record import ChildLineageRecord
from django_spec_agents.persistence.types.conversation import Conversation
from django_spec_agents.persistence.types.thread_ref import ThreadRef
from tests.named_agents.conftest import ana, bot, sponsor, triage  # noqa: F401
from tests.named_agents.testapp.models import TeamAgent
from tests.request_helpers import authed_request

pytestmark = pytest.mark.django_db(transaction=True)

PARENT = ThreadRef("p1", "main")
QUEUE = DefaultInboundQueue()


def _thread(*chain: tuple[str, str]) -> Conversation:
    record = ChildLineageRecord(PARENT, 1, None, chain=[list(pair) for pair in chain])
    return Conversation("c1", parent=PARENT, lineage=record)


async def _act(deps: AgentDeps, *chain: tuple[str, str]) -> AgentDeps:
    principals = named_agent_principals(TeamAgent)
    return await act_as_stored_chain(
        deps, _thread(*chain), agent_id="support", queue=QUEUE, principals=principals
    )


async def _reports(user: Any) -> list[str]:
    pending = await QUEUE.pending(PARENT, request=authed_request(str(user.pk)))
    return [message.body["output"] for message in pending]


async def test_deps_that_already_act_as_links_of_the_chain_take_the_whole_chain(
    triage: Any,
    bot: Any,
    ana: Any,  # noqa: F811
) -> None:
    person = ("user", str(ana.pk))
    held = AgentDeps(user=ana, principal=ana, chain=(("user", ana.pk),), ip_address="::1")

    deps = await _act(held, ("agent", "triage"), person)

    assert deps == replace(
        held, principal=ActingFor((bot, ana)), chain=(("agent", "triage"), person)
    )
    assert held.principal == ana


@pytest.mark.parametrize("lineage", [None, ChildLineageRecord(PARENT, 1, [])])
async def test_a_thread_with_no_chain_keeps_the_deps_it_had(lineage: Any) -> None:
    deps, thread = AgentDeps(user=None), Conversation("c1", parent=PARENT, lineage=lineage)

    assert await act_as_stored_chain(deps, thread, agent_id="support", queue=QUEUE) is deps


async def test_a_chain_with_no_principals_raises_and_never_runs_as_the_person() -> None:
    thread = _thread(("agent", "triage"), ("user", "7"))

    with pytest.raises(ValueError, match="pass principals="):
        await act_as_stored_chain(
            AgentDeps(user=User(pk=7)), thread, agent_id="support", queue=QUEUE
        )


async def test_a_budget_whose_principals_know_no_charter_is_refused_and_not_dropped(
    ana: Any,  # noqa: F811
) -> None:
    thread = _thread(("agent", "triage"), ("user", str(ana.pk)))
    assert thread.lineage is not None
    thread = replace(thread, lineage=replace(thread.lineage, budget="4"))

    with pytest.raises(ValueError, match="work has a budget"):
        await act_as_stored_chain(
            AgentDeps(user=ana),
            thread,
            agent_id="support",
            queue=QUEUE,
            principals=PrincipalResolvers().extend(agent=lambda _: ana),
        )


@pytest.mark.parametrize("named", [True, False])
async def test_a_principal_the_chain_leaves_out_is_never_dropped(
    triage: Any,
    ana: Any,
    sponsor: Any,
    named: bool,  # noqa: F811
) -> None:
    chain = (("user", sponsor.pk),) if named else ()
    held = AgentDeps(user=ana, principal=sponsor, chain=chain)

    with pytest.raises(PrincipalUnavailable, match="leaves out"):
        await _act(held, ("agent", "triage"), ("user", str(ana.pk)))
    assert await _reports(ana) == []


async def test_only_the_person_it_works_for_runs_a_stored_chain(
    triage: Any,
    ana: Any,
    sponsor: Any,  # noqa: F811
) -> None:
    person = ("user", str(ana.pk))
    for user, chain in ((None, (person,)), (None, ()), (sponsor, (person,)), (ana, ())):
        with pytest.raises(PrincipalUnavailable, match="Only the person"):
            await _act(AgentDeps(user=user), ("agent", "triage"), *chain)
    assert await _reports(ana) == []


async def test_a_link_that_may_no_longer_act_is_reported_to_the_parent(
    triage: Any,
    ana: Any,  # noqa: F811
) -> None:
    await sync_to_async(TeamAgent.objects.update)(enabled=False)

    with pytest.raises(PrincipalUnavailable) as refused:
        await _act(AgentDeps(user=ana), ("agent", "triage"), ("user", str(ana.pk)))
    with pytest.raises(ImproperlyConfigured):
        await _act(AgentDeps(user=ana), ("robot", "r2"), ("user", str(ana.pk)))

    [first, second] = await _reports(ana)
    assert first == str(refused.value)
    assert second and "robot" not in second


@pytest.mark.parametrize(
    ("thread", "tell", "told"),
    [
        (ThreadRef("c1", "support"), False, 0),
        (ThreadRef("c1", "support"), True, 1),
        (ThreadRef("c1", "main"), False, 1),
        (ThreadRef("c2", "support"), False, 1),
    ],
    ids=["told-already", "not-told-yet", "another-scope", "another-thread"],
)
async def test_only_the_first_run_of_its_own_thread_says_whether_a_refusal_is_told(
    triage: Any,
    ana: Any,
    thread: ThreadRef,
    tell: bool,
    told: int,  # noqa: F811
) -> None:
    asked: list[Exception] = []

    async def refuse(error: Exception) -> bool:
        asked.append(error)
        return tell

    await sync_to_async(TeamAgent.objects.update)(enabled=False)
    token = FIRST_RUN.set((thread, refuse))
    try:
        with pytest.raises(PrincipalUnavailable) as refused:
            await _act(AgentDeps(user=ana), ("agent", "triage"), ("user", str(ana.pk)))
    finally:
        FIRST_RUN.reset(token)

    assert asked == ([refused.value] if thread == ThreadRef("c1", "support") else [])
    assert len(await _reports(ana)) == told


ANA = User(pk=7)
CHAIN = (("agent", "triage"), ("user", "7"))
BOTH = SimpleNamespace(chain=("bot", ANA))


@pytest.mark.parametrize(
    "deps",
    [
        AgentDeps(user=ANA),
        AgentDeps(user=ANA, principal=BOTH, chain=(("agent", "other"), ("user", "7"))),
        AgentDeps(user=ANA, principal=ANA, chain=CHAIN),
        AgentDeps(user=User(pk=8), principal=BOTH, chain=CHAIN),
        AgentDeps(user=ANA, principal=ActingFor((ANA, User(pk=8))), chain=CHAIN),
        SimpleNamespace(user=ANA),
    ],
    ids=[
        "the-person-alone",
        "another-chain",
        "fewer-links",
        "another-person",
        "for-someone-else",
        "own-deps-type",
    ],
)
async def test_the_guard_refuses_deps_that_do_not_act_as_exactly_the_chain(deps: Any) -> None:
    with pytest.raises(ImproperlyConfigured, match="act_as_stored_chain"):
        await ActingChain(CHAIN).for_run(SimpleNamespace(deps=deps))  # ty: ignore[invalid-argument-type]


async def test_the_guard_lets_deps_that_act_as_the_chain_through_unchanged() -> None:
    deps = AgentDeps(user=ANA, principal=BOTH, chain=(("agent", "triage"), ("user", 7)))
    guard = ActingChain(CHAIN)

    assert await guard.for_run(SimpleNamespace(deps=deps)) is guard  # ty: ignore[invalid-argument-type]
    assert deps == AgentDeps(user=ANA, principal=BOTH, chain=(("agent", "triage"), ("user", 7)))


@pytest.mark.parametrize(
    ("principal", "user", "acts"),
    [("bot", None, True), (None, None, False), (BOTH, None, False), ("bot", ANA, False)],
    ids=["the-agent-alone", "no-principal", "for-someone", "as-its-sponsor"],
)
async def test_the_guard_of_a_duty_wants_the_agent_and_no_one_else(
    principal: Any, user: Any, acts: bool
) -> None:
    duty = (("agent", "triage"),)
    ctx: Any = SimpleNamespace(deps=SimpleNamespace(user=user, principal=principal, chain=duty))
    guard = ActingChain(duty)

    if acts:
        assert await guard.for_run(ctx) is guard
    else:
        with pytest.raises(ImproperlyConfigured, match="stored chain"):
            await guard.for_run(ctx)


@pytest.mark.parametrize("first", ["agent", "robot"])
async def test_a_chain_carries_a_charter_only_where_its_agent_has_one(
    triage: Any,
    bot: Any,
    ana: Any,
    first: str,  # noqa: F811
) -> None:
    person = ("user", str(ana.pk))
    known = named_agent_principals(TeamAgent).extend(robot=lambda _: bot)
    if first == "agent":
        known = PrincipalResolvers().extend(agent=lambda _: bot)

    deps = await act_as_stored_chain(
        AgentDeps(user=ana),
        _thread((first, "r2"), person),
        agent_id="support",
        queue=QUEUE,
        principals=known,
    )

    assert (deps.principal, deps.charter) == (ActingFor((bot, ana)), None)
