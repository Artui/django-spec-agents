from __future__ import annotations

from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import pytest
from asgiref.sync import async_to_sync, sync_to_async
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.exceptions import ImproperlyConfigured
from django.http import HttpRequest
from django.test import RequestFactory
from django_service_specs import (
    ActingFor,
    Affordance,
    Grant,
    Impersonating,
    NotPermitted,
    PermissionCheck,
    PermissionCheckDenied,
    PrincipalUnavailable,
    ServiceSpec,
    authorize,
)
from pydantic_ai import Agent
from pydantic_ai.messages import ModelRequest, ToolReturnPart
from pydantic_ai.models.test import TestModel

from django_spec_agents import AgentDeps
from django_spec_agents.agent.agent_factory import build_agent
from django_spec_agents.agent.types.agent_config import AgentConfig
from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.headless.run_headless import run_headless
from django_spec_agents.integrations.build_spec_capability import build_spec_capability
from django_spec_agents.persistence.types.conversation import Conversation
from django_spec_agents.policy.failure.utils import is_vouched_for_the_caller
from django_spec_agents.registry.tool_registry import ToolRegistry
from django_spec_agents.routines.run_agent_spec import run_agent_spec
from django_spec_agents.spec_tools import SpecToolset
from django_spec_agents.spec_tools.types.unguarded_spec_warning import UnguardedSpecWarning
from django_spec_agents.work_items.run_work_item import run_work_item
from tests import impersonation_policy
from tests.named_agents.testapp.models import TeamWork
from tests.routines.firing import AgentRunner
from tests.routines.testapp.models import TeamRoutine
from tests.spec_tools.kernel_specs import allow
from tests.spec_tools.test_spec_toolset import ctx_for

pytestmark = pytest.mark.django_db(transaction=True)

SEEN: list[Any] = []


def _orders(user: Any, impersonator: Any) -> dict[str, str]:
    """Read the orders."""
    SEEN.append((user, impersonator))
    return {"orders_of": user.username}


@pytest.fixture
def staff(db: None) -> Any:
    return get_user_model().objects.create_user(username="staff")


@pytest.fixture
def customer(db: None) -> Any:
    return get_user_model().objects.create_user(username="customer")


@pytest.fixture(autouse=True)
def policy(settings: Any, staff: Any, customer: Any) -> Iterator[None]:
    settings.SERVICE_SPECS_IMPERSONATION_POLICY = "tests.impersonation_policy.may_impersonate"
    impersonation_policy.ALLOWED.add((staff.pk, customer.pk))
    yield
    impersonation_policy.ALLOWED.clear()
    impersonation_policy.ASKED.clear()
    SEEN.clear()


def _toolset(*checks: PermissionCheck, service: Any = _orders, **kw: Any) -> SpecToolset:
    options = {name: kw.pop(name) for name in ("get_user", "exception_map") if name in kw}
    permissions = list(checks) or list(allow())
    spec = ServiceSpec(service=service, permissions=permissions, atomic=False, **kw)
    return SpecToolset({"orders": spec}, **options)


def _deps(staff: Any, customer: Any, **context: Any) -> AgentDeps:
    return AgentDeps(user=staff, principal=Impersonating(staff, customer), call_context=context)


async def _call(toolset: SpecToolset, deps: AgentDeps) -> Any:
    ctx = ctx_for(deps=deps)
    tools = await toolset.get_tools(ctx)
    return await toolset.call_tool("orders", {}, ctx, tools["orders"])


def _request(user: Any) -> HttpRequest:
    request = RequestFactory().get("/")
    request.user = user
    return request


async def test_a_tool_answers_as_the_subject_and_names_the_actor(staff: Any, customer: Any) -> None:
    assert await _call(_toolset(), _deps(staff, customer)) == {"orders_of": "customer"}
    assert [(customer, staff)] == SEEN


async def test_the_checks_are_asked_about_the_subject_alone(staff: Any, customer: Any) -> None:
    asked: list[Any] = []

    class _IsStaff(PermissionCheck):
        def has_permission(self, principal: Any, spec: Any, call_context: Any) -> bool:
            asked.extend([principal, call_context["request"].user])
            return False

    with pytest.raises(PermissionCheckDenied):
        await _call(_toolset(_IsStaff()), _deps(staff, customer, request=_request(staff)))

    assert asked == [customer, customer]


async def test_spec_code_reads_the_subject_on_the_request_and_the_view(
    staff: Any, customer: Any
) -> None:
    request = _request(staff)
    view = SimpleNamespace(request=_request(staff))
    seen: list[Any] = []

    async def _auser(stood_in: Any) -> Any:
        return await stood_in.auser()

    def read(request: Any, view: Any) -> dict[str, bool]:
        """Read who asks."""
        seen.extend([request.user, async_to_sync(_auser)(request), view.request.user])
        return {"ok": True}

    await _call(_toolset(service=read), _deps(staff, customer, request=request, view=view))

    assert seen == [customer] * 3
    assert (request.user, view.request.user) == (staff, staff)


async def test_a_spec_with_no_permissions_is_granted_to_the_impersonation(
    staff: Any, customer: Any
) -> None:
    spec = ServiceSpec(service=_orders, atomic=False)
    with pytest.warns(UnguardedSpecWarning):
        toolset = SpecToolset({"orders": spec}, require_permissions=False)

    assert await _call(toolset, _deps(staff, customer)) == {"orders_of": "customer"}


async def _refused(toolset: SpecToolset, deps: AgentDeps, error: type[Exception]) -> Exception:
    with pytest.raises(error) as raised:
        await _call(toolset, deps)
    assert SEEN == []
    return raised.value


async def test_a_spec_that_opts_out_is_refused_and_the_refusal_is_vouched(
    staff: Any, customer: Any
) -> None:
    toolset = _toolset(allow_impersonation=False)

    error = await _refused(toolset, _deps(staff, customer), NotPermitted)

    assert is_vouched_for_the_caller(error)
    assert await _call(toolset, AgentDeps(user=customer)) == {"orders_of": "customer"}


@pytest.mark.parametrize("policy_set", [True, False], ids=["policy-says-no", "no-policy"])
async def test_an_impersonation_nobody_allowed_is_refused(
    settings: Any, staff: Any, customer: Any, policy_set: bool
) -> None:
    impersonation_policy.ALLOWED.clear()
    if not policy_set:
        settings.SERVICE_SPECS_IMPERSONATION_POLICY = None

    error = await _refused(_toolset(), _deps(staff, customer), NotPermitted)

    assert is_vouched_for_the_caller(error)


async def test_a_right_withdrawn_between_two_calls_stops_the_second(
    staff: Any, customer: Any
) -> None:
    toolset, deps = _toolset(), _deps(staff, customer)
    await _call(toolset, deps)
    SEEN.clear()
    impersonation_policy.ALLOWED.clear()

    await _refused(toolset, deps, NotPermitted)


@pytest.mark.parametrize("withdrawn", ["permission", "account"])
async def test_a_policy_that_loads_the_actor_again_sees_a_right_withdrawn_mid_run(
    settings: Any, staff: Any, customer: Any, withdrawn: str
) -> None:
    settings.SERVICE_SPECS_IMPERSONATION_POLICY = "tests.impersonation_policy.may_change_users"
    permission = await Permission.objects.aget(codename="change_user")
    await staff.user_permissions.aadd(permission)
    toolset, deps = _toolset(), _deps(staff, customer)
    await _call(toolset, deps)
    SEEN.clear()
    if withdrawn == "permission":
        await staff.user_permissions.aremove(permission)
    else:
        await get_user_model().objects.filter(pk=staff.pk).aupdate(is_active=False)

    await _refused(toolset, deps, NotPermitted)


@pytest.mark.parametrize("side", ["actor", "subject"])
async def test_either_person_deactivated_mid_run_refuses_the_call(
    staff: Any, customer: Any, side: str
) -> None:
    deps = _deps(staff, customer)
    getattr(deps.principal, side).is_active = False

    error = await _refused(_toolset(), deps, PrincipalUnavailable)

    assert is_vouched_for_the_caller(error)
    assert impersonation_policy.ASKED == []


async def test_nothing_runs_as_the_subject_before_the_policy_is_asked(
    staff: Any, customer: Any
) -> None:
    impersonation_policy.ALLOWED.clear()
    ran: list[str] = []

    class _Seeded(SpecToolset):
        def call_seeds(self, *, ctx: Any, tool_name: str) -> Any:
            ran.append("seeds")
            return {}

    spec = ServiceSpec(service=_orders, permissions=list(allow()), atomic=False)
    toolset = _Seeded({"orders": spec})
    deps = _deps(staff, customer)

    await _refused(toolset, deps, NotPermitted)
    assert ran == []

    impersonation_policy.ALLOWED.add((staff.pk, customer.pk))
    assert await _call(toolset, deps) == {"orders_of": "customer"}
    assert ran == ["seeds"]


def _closed(asked: list[Any]) -> Affordance:
    def open_now(user: Any) -> bool:
        asked.append(user)
        return False

    return Affordance(code="closed", reason="Overdue invoices.", when=open_now)


async def test_a_condition_is_asked_of_the_subject_when_listing(staff: Any, customer: Any) -> None:
    asked: list[Any] = []
    toolset = _toolset(affordances=[_closed(asked)])
    ctx = ctx_for(deps=_deps(staff, customer))

    assert "Overdue invoices." in str(await toolset.get_instructions(ctx))
    assert asked and all(user == customer for user in asked)


@pytest.mark.parametrize("refused_by", ["policy", "spec", "deactivated"])
async def test_a_refused_impersonation_is_told_no_condition(
    staff: Any, customer: Any, refused_by: str
) -> None:
    if refused_by == "policy":
        impersonation_policy.ALLOWED.clear()
    staff.is_active = refused_by != "deactivated"
    asked: list[Any] = []
    opts_out = {"allow_impersonation": False} if refused_by == "spec" else {}
    toolset = _toolset(affordances=[_closed(asked)], **opts_out)

    told = await toolset.get_instructions(ctx_for(deps=_deps(staff, customer)))

    assert "Overdue invoices." not in str(told)
    assert asked == []


async def test_the_exception_map_answers_a_refused_impersonation(staff: Any, customer: Any) -> None:
    answers = {NotPermitted: lambda exc: "not while impersonating"}
    toolset = _toolset(allow_impersonation=False, exception_map=answers)

    assert await _call(toolset, _deps(staff, customer)) == "not while impersonating"


@pytest.mark.parametrize("answer", ["actor", "subject", "a-copy", "a-chain"])
async def test_a_get_user_that_answers_with_anyone_else_is_refused(
    staff: Any, customer: Any, answer: str
) -> None:
    answered = {
        "actor": staff,
        "subject": customer,
        "a-copy": Impersonating(staff, customer),
        "a-chain": ActingFor((staff, customer)),
    }[answer]
    toolset = _toolset(get_user=lambda ctx: answered)

    with pytest.raises(ImproperlyConfigured, match="Impersonating"):
        await _call(toolset, _deps(staff, customer))

    assert SEEN == []


async def test_a_get_user_may_not_impersonate_behind_the_runs_back(
    staff: Any, customer: Any
) -> None:
    toolset = _toolset(get_user=lambda ctx: Impersonating(ctx.deps.user, customer))

    with pytest.raises(ImproperlyConfigured, match="Impersonating"):
        await _call(toolset, AgentDeps(user=staff))

    assert SEEN == []


@pytest.mark.parametrize("own_deps", [True, False], ids=["own-deps-type", "set-afterwards"])
async def test_an_impersonation_beside_another_user_is_refused_at_the_call(
    staff: Any, customer: Any, own_deps: bool
) -> None:
    deps: Any = SimpleNamespace() if own_deps else AgentDeps(user=customer)
    deps.user, deps.principal = customer, Impersonating(staff, customer)
    toolset = _toolset(get_user=lambda ctx: ctx.deps.principal)

    with pytest.raises(ImproperlyConfigured, match="whose actor is not"):
        await toolset.call_tool("orders", {}, ctx_for(deps=deps), None)  # ty: ignore[invalid-argument-type]

    assert SEEN == []


@pytest.mark.parametrize(
    "spec",
    [
        run_headless(AgentRunner(model=None), permissions=list(allow())),
        run_agent_spec(TeamRoutine, AgentRunner(model=None), timeout=5.0),
        run_work_item(TeamWork, AgentRunner(model=None), timeout=5.0),
    ],
    ids=["run_headless", "run_agent_spec", "run_work_item"],
)
async def test_no_run_is_started_as_the_subject(staff: Any, customer: Any, spec: Any) -> None:
    whom = Impersonating(staff, customer)

    with pytest.raises(NotPermitted):
        await sync_to_async(authorize)(spec, whom, grant=Grant(spec, whom))


async def test_a_bare_refusal_from_a_service_that_deactivates_its_user_is_not_vouched(
    staff: Any,
) -> None:
    def close(user: Any) -> None:
        """Close the account."""
        user.is_active = False
        raise NotPermitted("order 7 is not yours")

    with pytest.raises(NotPermitted) as raised:
        await _call(_toolset(service=close), AgentDeps(user=staff))

    assert not is_vouched_for_the_caller(raised.value)


async def test_a_run_with_no_impersonation_asks_no_policy_and_names_no_actor(staff: Any) -> None:
    assert await _call(_toolset(), AgentDeps(user=staff)) == {"orders_of": "staff"}
    assert [(staff, None)] == SEEN
    assert impersonation_policy.ASKED == []


async def test_the_model_reads_a_refusal_and_the_run_goes_on(staff: Any, customer: Any) -> None:
    spec = ServiceSpec(
        service=_orders, permissions=list(allow()), atomic=False, allow_impersonation=False
    )
    config = AgentConfig(model=TestModel(), capabilities=[build_spec_capability({"orders": spec})])
    agent: Agent[AgentDeps, Any] = build_agent(ToolRegistry(), config)

    result = await agent.run("go", deps=_deps(staff, customer))

    [answer] = [
        part
        for message in result.all_messages()
        if isinstance(message, ModelRequest)
        for part in message.parts
        if isinstance(part, ToolReturnPart)
    ]
    assert answer.outcome == "failed"
    assert "refused the call" in str(answer.content)
    assert SEEN == []


async def test_the_thread_is_the_actors_and_never_in_the_subjects_history(
    staff: Any, customer: Any
) -> None:
    request, store = _request(staff), DefaultConversationStore()
    await _call(_toolset(), _deps(staff, customer, request=request))

    await store.save(Conversation(thread_id="t-1", messages=[]), request=request)

    assert [meta.thread_id for meta in await store.list(request=request)] == ["t-1"]
    assert await store.list(request=_request(customer)) == []
    assert await sync_to_async(lambda: request.user.username)() == "staff"
