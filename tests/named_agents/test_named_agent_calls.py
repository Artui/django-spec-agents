from __future__ import annotations

import copy
import json
from types import SimpleNamespace
from typing import Any

import pytest
from asgiref.sync import async_to_sync, sync_to_async
from django.core.exceptions import ImproperlyConfigured
from django.http import HttpRequest
from django.test import RequestFactory
from django_service_specs import (
    ActingFor,
    Affordance,
    PermissionCheck,
    PermissionCheckDenied,
    PrincipalUnavailable,
    ServiceSpec,
    resolve_acting_for,
)

from django_spec_agents import AgentDeps, memory_namespace_for_run
from django_spec_agents.named_agents.act_as_named_agent import act_as_named_agent
from django_spec_agents.named_agents.named_agent_principals import named_agent_principals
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


class _ViewsUserMayRefund(PermissionCheck):
    message = "No refunds."

    def has_permission(self, principal: Any, spec: Any, call_context: Any) -> bool:
        return getattr(call_context["view"].request.user, "may_refund", False)


@pytest.mark.parametrize("context_request", [True, False], ids=["beside-a-request", "view-only"])
async def test_a_check_reading_the_views_request_never_judges_the_person_for_the_agent(
    triage: TeamAgent, ana: Any, context_request: bool
) -> None:
    ana.may_refund = True
    request = RequestFactory().get("/")
    request.user = ana
    view = SimpleNamespace(request=request)
    deps = await _deps(ana)
    deps.call_context = {"view": view, **({"request": request} if context_request else {})}

    with pytest.raises(PermissionCheckDenied):
        await _call(_toolset(_ViewsUserMayRefund()), deps)

    assert SEEN == []
    assert view.request is request and request.user is ana


async def test_a_views_request_is_the_requests_stand_in_and_its_rest_its_own(
    triage: TeamAgent, ana: Any
) -> None:
    request = RequestFactory().get("/")
    request.user = ana
    view = SimpleNamespace(request=request, kwargs={"pk": "1"})
    seen: dict[str, Any] = {}

    def read(view: Any, request: Any) -> dict[str, bool]:
        """Read the view."""
        seen.update(same=view.request is request, user=view.request.user, kwargs=view.kwargs)
        seen["is_view"] = isinstance(view, SimpleNamespace)
        return {"ok": True}

    deps = await _deps(ana)
    deps.call_context = {"request": request, "view": view}
    await _call(_toolset(*allow(), service=read), deps)

    assert seen == {"same": True, "user": deps.principal, "kwargs": {"pk": "1"}, "is_view": True}


async def test_a_view_with_a_request_of_its_own_keeps_it(triage: TeamAgent, ana: Any) -> None:
    request = RequestFactory().get("/")
    request.user = ana
    view = SimpleNamespace(request=SimpleNamespace(user=ana, query_params={"q": "x"}))
    seen: dict[str, Any] = {}

    def read(view: Any, request: Any) -> dict[str, bool]:
        """Read both requests."""
        seen["query"] = getattr(view.request, "query_params", None)
        seen["users"] = [view.request.user, request.user]
        seen["path"] = request.path
        return {"ok": True}

    deps = await _deps(ana)
    deps.call_context = {"request": request, "view": view}
    await _call(_toolset(*allow(), service=read), deps)

    assert seen == {"query": {"q": "x"}, "users": [deps.principal] * 2, "path": "/"}


async def test_a_view_with_no_request_is_handed_over_as_it_is(triage: TeamAgent, ana: Any) -> None:
    view = SimpleNamespace(kwargs={})
    seen: list[Any] = []

    def read(view: Any) -> dict[str, bool]:
        """Read the view."""
        seen.append(view)
        return {"ok": True}

    deps = await _deps(ana)
    deps.call_context = {"view": view}
    await _call(_toolset(*allow(), service=read), deps)

    assert seen[0] is view


async def test_a_stand_ins_copy_still_answers_with_the_chain(triage: TeamAgent, ana: Any) -> None:
    request = RequestFactory().get("/orders/")
    request.user = ana
    view = SimpleNamespace(request=request)
    seen: dict[str, Any] = {}

    def read(view: Any, request: Any) -> dict[str, bool]:
        """Copy both."""
        duplicate = copy.copy(request)
        duplicate.marked = True
        seen.update(user=duplicate.user, path=duplicate.path, stand_in=duplicate is request)
        seen.update(view_user=copy.copy(view).request.user, marked=hasattr(request, "marked"))
        return {"ok": True}

    deps = await _deps(ana)
    deps.call_context = {"request": request, "view": view}
    await _call(_toolset(*allow(), service=read), deps)

    assert seen == {
        "user": deps.principal,
        "path": "/orders/",
        "stand_in": False,
        "view_user": deps.principal,
        "marked": False,
    }


async def test_a_stand_in_around_a_stand_in_is_still_a_request(triage: TeamAgent, ana: Any) -> None:
    request = RequestFactory().get("/orders/")
    request.user = ana
    seen: list[Any] = []

    def read(request: Any) -> dict[str, bool]:
        """Keep the request."""
        seen.append(request)
        return {"ok": True}

    toolset = _toolset(*allow(), service=read)
    await _call(toolset, await _deps(ana, request=request))
    deps = await _deps(ana, request=seen[0])
    await _call(toolset, deps)

    assert seen[1] is not seen[0]
    assert isinstance(seen[1], HttpRequest)
    assert seen[1].user is deps.principal


async def test_a_requests_own_underscore_request_is_not_shadowed(
    triage: TeamAgent, ana: Any
) -> None:
    request = RequestFactory().get("/")
    request.user = ana
    request._request = "the wrapped one"
    seen: list[Any] = []

    def read(request: Any) -> dict[str, bool]:
        """Read what a DRF request wraps."""
        seen.append(request._request)
        return {"ok": True}

    await _call(_toolset(*allow(), service=read), await _deps(ana, request=request))

    assert seen == ["the wrapped one"]


async def test_a_named_run_with_no_request_hands_over_none(triage: TeamAgent, ana: Any) -> None:
    seen: list[Any] = []

    def read(request: Any) -> dict[str, bool]:
        """Read the request."""
        seen.append(request)
        return {"ok": True}

    await _call(_toolset(*allow(), service=read), await _deps(ana))

    assert len(seen) == 1 and seen[0] is None


async def test_a_condition_reading_the_requests_user_sees_the_chain_when_listing(
    triage: TeamAgent, ana: Any
) -> None:
    request = RequestFactory().get("/")
    request.user = ana
    asked: list[Any] = []

    def open_now(request: Any) -> bool:
        asked.append(request.user)
        return True

    condition = Affordance(code="closed", reason="Closed.", when=open_now)
    deps = await _deps(ana, request=request)
    ctx = ctx_for(deps=deps)

    await _toolset(*allow(), affordances=[condition]).get_tools(ctx)

    assert asked == [deps.principal]


def _answering_the_user(*checks: PermissionCheck, **kw: Any) -> SpecToolset:
    spec = ServiceSpec(service=_refund, permissions=list(checks), atomic=False, **kw)
    return SpecToolset({"refund": spec}, get_user=lambda ctx: ctx.deps.user)


async def test_a_get_user_that_drops_the_agent_is_refused_at_the_call(
    triage: TeamAgent, ana: Any
) -> None:
    with pytest.raises(ImproperlyConfigured, match="ActingFor"):
        await _call(_answering_the_user(*allow()), await _deps(ana))

    assert SEEN == []


async def test_a_get_user_that_drops_the_agent_is_refused_at_the_listing(
    triage: TeamAgent, ana: Any
) -> None:
    asked: list[Any] = []

    def open_now(user: Any) -> bool:
        asked.append(user)
        return True

    condition = Affordance(code="closed", reason="Closed.", when=open_now)
    ctx = ctx_for(deps=await _deps(ana))

    with pytest.raises(ImproperlyConfigured, match="ActingFor"):
        await _answering_the_user(*allow(), affordances=[condition]).get_tools(ctx)

    assert asked == []


async def test_a_get_user_may_answer_with_the_user_beside_a_lone_principal(
    ana: Any, sponsor: Any
) -> None:
    await _call(_answering_the_user(*allow()), AgentDeps(user=ana, principal=sponsor))

    assert [ana] == SEEN


async def test_the_documented_worker_recipe_still_needs_every_link(
    triage: TeamAgent, bot: Bot, ana: Any
) -> None:
    queued = json.dumps((await _deps(ana)).chain)
    asked: list[Any] = []

    class _Asked(PermissionCheck):
        def has_permission(self, principal: Any, spec: Any) -> bool:
            asked.append(principal)
            return True

    def in_the_worker() -> AgentDeps:
        chain = tuple((kind, identifier) for kind, identifier in json.loads(queued))
        principals = named_agent_principals(TeamAgent)
        principal = resolve_acting_for(chain, principal_resolvers=principals)
        return AgentDeps(user=principal.chain[-1], principal=principal, chain=chain)

    deps = await sync_to_async(in_the_worker)()
    await _call(_toolset(_Asked()), deps)

    assert asked == [bot, ana]
    assert [ActingFor((bot, ana))] == SEEN
    assert deps.user == ana
    assert memory_namespace_for_run(deps) == "agent-triage"


async def test_the_requests_user_has_no_user_attributes_to_judge_by(
    triage: TeamAgent, ana: Any
) -> None:
    class _NotBanned(PermissionCheck):
        def has_permission(self, principal: Any, spec: Any, call_context: Any) -> bool:
            return not getattr(call_context["request"].user, "is_banned", False)

    class _Staff(PermissionCheck):
        def has_permission(self, principal: Any, spec: Any, call_context: Any) -> bool:
            return call_context["request"].user.is_staff

    ana.is_banned = True
    request = RequestFactory().get("/")
    request.user = ana

    await _call(_toolset(_NotBanned()), await _deps(ana, request=request))
    assert len(SEEN) == 1
    with pytest.raises(AttributeError, match="is_staff"):
        await _call(_toolset(_Staff()), await _deps(ana, request=request))


async def test_what_else_a_run_carries_still_names_the_person(triage: TeamAgent, ana: Any) -> None:
    request = RequestFactory().get("/")
    request.user = request._cached_user = ana
    request.session = {"actor": ana.pk}
    seen: list[Any] = []

    class _Reads(PermissionCheck):
        def has_permission(self, principal: Any, spec: Any, call_context: Any) -> bool:
            stood_in = call_context["request"]
            seen.extend([stood_in._cached_user, stood_in.session["actor"], call_context["actor"]])
            return True

    deps = await _deps(ana)
    deps.call_context = {"request": request, "actor": ana}
    await _call(_toolset(_Reads()), deps)

    assert seen[:3] == [ana, ana.pk, ana]
