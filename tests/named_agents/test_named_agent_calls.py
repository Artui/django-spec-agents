from __future__ import annotations

from typing import Any

import pytest
from asgiref.sync import sync_to_async
from django.http import HttpRequest
from django.test import RequestFactory
from django_service_specs import (
    ActingFor,
    Affordance,
    PermissionCheck,
    PermissionCheckDenied,
    PrincipalUnavailable,
    ServiceSpec,
)

from django_spec_agents import AgentDeps
from django_spec_agents.named_agents.act_as_named_agent import act_as_named_agent
from django_spec_agents.policy.failure.utils import is_vouched_for_the_caller
from django_spec_agents.spec_tools import SpecToolset
from tests.named_agents.testapp.models import Bot, TeamAgent
from tests.spec_tools.kernel_specs import allow
from tests.spec_tools.test_spec_toolset import ctx_for

pytestmark = pytest.mark.django_db(transaction=True)


class _MayRefund(PermissionCheck):
    message = "No refunds."

    def has_permission(self, principal: Any, spec: Any) -> bool:
        return getattr(principal, "may_refund", False)


class _RequestUserMayRefund(PermissionCheck):
    message = "No refunds."

    def has_permission(self, principal: Any, spec: Any, call_context: Any) -> bool:
        return getattr(call_context["request"].user, "may_refund", False)


SEEN: list[Any] = []


def _refund(user: Any) -> dict[str, bool]:
    """Refund an order."""
    SEEN.append(user)
    return {"refunded": True}


@pytest.fixture(autouse=True)
def _nothing_seen() -> None:
    SEEN.clear()


def _toolset(*checks: PermissionCheck, service: Any = _refund, **kw: Any) -> SpecToolset:
    spec = ServiceSpec(service=service, permissions=list(checks), atomic=False, **kw)
    return SpecToolset({"refund": spec})


async def _call(toolset: SpecToolset, deps: AgentDeps) -> Any:
    ctx = ctx_for(deps.user)
    ctx.deps = deps
    tools = await toolset.get_tools(ctx)
    return await toolset.call_tool("refund", {}, ctx, tools["refund"])


async def _deps(ana: Any, *, request: HttpRequest | None = None) -> AgentDeps:
    context = {} if request is None else {"request": request}
    deps = AgentDeps(user=ana, call_context=context)
    return await sync_to_async(act_as_named_agent)(deps, TeamAgent, "triage")


async def test_an_agent_calls_what_both_it_and_the_person_may(
    triage: TeamAgent, bot: Bot, ana: Any
) -> None:
    await Bot.objects.aupdate(may_refund=True)
    ana.may_refund = True

    assert await _call(_toolset(_MayRefund()), await _deps(ana)) == {"refunded": True}
    assert [ActingFor((bot, ana))] == SEEN


@pytest.mark.parametrize(
    ("bot_may", "ana_may"), [(True, False), (False, True)], ids=["not-the-person", "not-the-agent"]
)
async def test_a_call_either_link_may_not_make_is_refused(
    triage: TeamAgent, ana: Any, bot_may: bool, ana_may: bool
) -> None:
    await Bot.objects.aupdate(may_refund=bot_may)
    ana.may_refund = ana_may

    with pytest.raises(PermissionCheckDenied):
        await _call(_toolset(_MayRefund()), await _deps(ana))

    assert SEEN == []


async def test_a_check_reading_the_requests_user_never_judges_the_person_for_the_agent(
    triage: TeamAgent, ana: Any
) -> None:
    ana.may_refund = True
    request = RequestFactory().get("/")
    request.user = ana
    deps = await _deps(ana, request=request)

    with pytest.raises(PermissionCheckDenied):
        await _call(_toolset(_RequestUserMayRefund()), deps)

    assert SEEN == []
    assert request.user is ana


async def test_the_rest_of_the_request_is_the_requests_own(triage: TeamAgent, ana: Any) -> None:
    request = RequestFactory().get("/orders/", {"page": "2"})
    request.user = ana
    seen: dict[str, Any] = {}

    async def _auser(stood_in: Any) -> Any:
        return await stood_in.auser()

    def read(request: Any) -> dict[str, bool]:
        """Read the request."""
        from asgiref.sync import async_to_sync

        request.marked = True
        seen.update(
            is_request=isinstance(request, HttpRequest),
            url=request.build_absolute_uri(),
            user=request.user,
            auser=async_to_sync(_auser)(request),
        )
        return {"ok": True}

    deps = await _deps(ana, request=request)
    await _call(_toolset(*allow(), service=read), deps)

    assert seen == {
        "is_request": True,
        "url": "http://testserver/orders/?page=2",
        "user": deps.principal,
        "auser": deps.principal,
    }
    assert request.marked is True


async def test_a_run_with_no_named_agent_hands_over_its_user_and_its_very_request(ana: Any) -> None:
    request = RequestFactory().get("/")
    request.user = ana
    seen: list[Any] = []

    def read(request: Any, user: Any) -> dict[str, bool]:
        """Read the request."""
        seen.extend([request, user])
        return {"ok": True}

    deps = AgentDeps(user=ana, call_context={"request": request})
    await _call(_toolset(*allow(), service=read), deps)

    assert seen[0] is request
    assert seen[1] is ana


async def test_a_lone_principal_is_dispatched_in_the_users_place(ana: Any, sponsor: Any) -> None:
    request = RequestFactory().get("/")
    request.user = ana
    seen: list[Any] = []

    def read(request: Any, user: Any) -> dict[str, bool]:
        """Read the request."""
        seen.extend([request.user, user])
        return {"ok": True}

    deps = AgentDeps(user=ana, principal=sponsor, call_context={"request": request})
    await _call(_toolset(*allow(), service=read), deps)

    assert seen == [sponsor, sponsor]


async def test_a_hosts_own_get_user_that_answers_with_a_chain_covers_the_request_too(
    bot: Bot, ana: Any
) -> None:
    ana.may_refund = True
    request = RequestFactory().get("/")
    request.user = ana
    spec = ServiceSpec(service=_refund, permissions=[_RequestUserMayRefund()], atomic=False)
    toolset = SpecToolset({"refund": spec}, get_user=lambda ctx: ActingFor((bot, ctx.deps.user)))

    with pytest.raises(PermissionCheckDenied):
        await _call(toolset, AgentDeps(user=ana, call_context={"request": request}))

    assert SEEN == []


async def test_a_condition_is_asked_of_the_whole_chain(triage: TeamAgent, ana: Any) -> None:
    asked: list[Any] = []

    def open_now(user: Any) -> bool:
        asked.append(user)
        return True

    condition = Affordance(code="closed", reason="Closed.", when=open_now)
    deps = await _deps(ana)
    await _call(_toolset(*allow(), affordances=[condition]), deps)

    assert asked and all(user == deps.principal for user in asked)


@pytest.mark.parametrize("link", ["person", "agent"])
async def test_a_link_deactivated_mid_run_refuses_the_call_and_the_refusal_is_vouched(
    triage: TeamAgent, ana: Any, link: str
) -> None:
    deps = await _deps(ana)
    deps.principal.chain[1 if link == "person" else 0].is_active = False

    with pytest.raises(PrincipalUnavailable) as raised:
        await _call(_toolset(*allow()), deps)

    assert is_vouched_for_the_caller(raised.value)
    assert SEEN == []
