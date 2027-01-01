from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from typing import Any

import pytest
from asgiref.sync import sync_to_async
from django.contrib.auth.models import User
from django.db.models import Q
from django_service_specs import (
    Affordance,
    Grant,
    Impersonating,
    NotPermitted,
    Parameter,
    Parameters,
    PermissionCheck,
    PermissionCheckDenied,
    PrincipalUnavailable,
    SelectorKind,
    SelectorSpec,
    ServerArguments,
    ServiceError,
    ServiceSpec,
    dispatch,
)
from pydantic_ai import Agent, DeferredToolRequests, DeferredToolResults, ToolFailed
from pydantic_ai.messages import RetryPromptPart, ToolReturnPart

from django_spec_agents import (
    AgentDeps,
    ToolFailurePolicy,
    ToolGuard,
    ToolGuardConfig,
    ToolRegistry,
)
from django_spec_agents.spec_tools import SpecToolset
from django_spec_agents.testing import tool_calling_model
from docs.examples.declared_checks_first import (
    CHANGE_EMAIL,
    check_only,
    checked_first,
    find_account,
    still_open,
    toolset,
)
from tests import impersonation_policy
from tests.spec_tools.test_spec_toolset import ctx_for

pytestmark = pytest.mark.django_db(transaction=True)

_TOOL = "change_email"
_NEW = "new@example.com"


class _Held(Exception):
    """A project's own error, which only its ``exception_map`` knows."""


def _held(**pool: Any) -> None:
    raise _Held("This account is on hold.")


def _answer_held(error: BaseException) -> Any:
    raise ToolFailed(str(error))


def _broken(**pool: Any) -> None:
    raise RuntimeError("The directory is down.")


@pytest.fixture
def staff() -> User:
    User.objects.create(username="root", is_superuser=True)
    User.objects.create(username="ann", email="ann@example.com")
    User.objects.create(username="gone", is_active=False)
    return User.objects.create(username="staff", is_staff=True)


def _served(spec: ServiceSpec, **options: Any) -> SpecToolset:
    """The recipe's toolset over another spec, both halves built with ``options``."""
    return _checked(spec, SpecToolset({_TOOL: check_only(spec)}, **options), **options)


def _checked(spec: ServiceSpec, checks: SpecToolset, **options: Any) -> SpecToolset:
    class Served(SpecToolset):
        async def get_tools(self, ctx: Any) -> Any:
            tools = await super().get_tools(ctx)
            return {name: checked_first(tool, checks) for name, tool in tools.items()}

    return Served({_TOOL: spec}, **options)


def _agent(
    args: dict[str, Any], served: SpecToolset = toolset, *, policy: bool = True, **kwargs: Any
) -> Agent[Any, Any]:
    guard = ToolGuard(ToolRegistry(), config=ToolGuardConfig(enabled=True))
    return Agent(
        tool_calling_model(_TOOL, args, **kwargs),
        deps_type=AgentDeps,
        output_type=[str, DeferredToolRequests],
        toolsets=[served],
        capabilities=[ToolFailurePolicy(), guard] if policy else [guard],
    )


def _args(username: str = "ann", email: str = _NEW) -> dict[str, Any]:
    return {"username": username, "email": email}


def _parts(result: Any, kind: Any) -> list[Any]:
    return [
        part
        for message in result.all_messages()
        for part in message.parts
        if isinstance(part, kind)
    ]


def _failed_with(result: Any) -> str:
    """The content of the run's one tool result, which failed, in a run that went on."""
    assert result.output == "done"
    [part] = _parts(result, ToolReturnPart)
    assert part.outcome == "failed"
    return part.content


async def _approve(agent: Agent[Any, Any], parked: Any, user: User) -> Any:
    return await agent.run(
        message_history=parked.all_messages(),
        deferred_tool_results=DeferredToolResults(
            approvals={call.tool_call_id: True for call in parked.output.approvals}
        ),
        deps=AgentDeps(user=user),
    )


def _counting(calls: list[str]) -> Callable[..., Any]:
    def counted(**pool: Any) -> None:
        calls.append("service")

    return counted


async def _email(username: str = "ann") -> str:
    return (await User.objects.aget(username=username)).email


async def test_a_good_call_asks_the_person_and_runs_only_once_approved(staff: User) -> None:
    ran: list[str] = []
    served = _served(CHANGE_EMAIL.derive(service=_counting(ran)))
    agent = _agent(_args(), served)

    parked = await agent.run("go", deps=AgentDeps(user=staff))

    assert [call.tool_name for call in parked.output.approvals] == [_TOOL]
    assert ran == []

    result = await _approve(agent, parked, staff)

    assert result.output == "done"
    assert ran == ["service"]


async def test_the_recipe_as_written_changes_the_address_once_approved(staff: User) -> None:
    agent = _agent(_args())
    parked = await agent.run("go", deps=AgentDeps(user=staff))
    assert await _email() == "ann@example.com"

    result = await _approve(agent, parked, staff)

    [part] = _parts(result, ToolReturnPart)
    assert (part.outcome, part.content) == ("success", {"email": _NEW})
    assert await _email() == _NEW


@pytest.mark.parametrize(
    ("args", "said"),
    [
        (_args(email="nowhere"), "email: Enter a valid email address."),
        ({"username": "ann"}, "email: This field is required."),
        ({"email": _NEW}, "username"),
    ],
    ids=["bad", "missing-field", "missing-read"],
)
async def test_a_wrong_argument_is_handed_back_before_the_person_is_asked(
    staff: User, args: dict[str, Any], said: str
) -> None:
    result = await _agent(args, retry_args=_args()).run("go", deps=AgentDeps(user=staff))

    # A tool return marked "retried", or a retry prompt on an older pydantic-ai.
    [retry] = _parts(result, ToolReturnPart | RetryPromptPart)
    assert getattr(retry, "outcome", "retried") == "retried"
    assert said in str(retry.content)
    assert [call.args for call in result.output.approvals] == [_args()]


async def test_a_missing_row_is_a_failed_result_and_nobody_is_asked(staff: User) -> None:
    result = await _agent(_args("nan")).run("go", deps=AgentDeps(user=staff))

    assert _failed_with(result) == "not found"


async def test_a_precondition_answers_before_the_person_is_asked(staff: User) -> None:
    result = await _agent(_args("gone")).run("go", deps=AgentDeps(user=staff))

    assert _failed_with(result) == "This account is closed."


async def test_an_affordance_answers_before_the_person_is_asked(staff: User) -> None:
    unverified = Affordance(
        code="unverified",
        reason="This address is not verified yet.",
        when=~Q(first_name=""),
    )
    served = _served(CHANGE_EMAIL.derive(affordances=[unverified]))

    result = await _agent(_args(), served).run("go", deps=AgentDeps(user=staff))

    assert _failed_with(result) == "This address is not verified yet. (code: unverified)"


async def test_a_refused_row_ends_the_run_and_nobody_is_asked(staff: User) -> None:
    with pytest.raises(PermissionCheckDenied) as refused:
        await _agent(_args("root")).run("go", deps=AgentDeps(user=staff))

    assert refused.value.stage == "target"


@pytest.mark.parametrize("policy", [True, False], ids=["policy", "no-policy"])
async def test_a_refused_caller_is_a_failed_result_and_the_run_goes_on(
    staff: User, policy: bool
) -> None:
    ann = await User.objects.aget(username="ann")

    result = await _agent(_args(), policy=policy).run("go", deps=AgentDeps(user=ann))

    assert _failed_with(result) == "You do not have permission to perform this action."
    assert await _email() == "ann@example.com"


async def test_a_deactivated_user_ends_the_run_though_the_policy_would_answer(
    staff: User,
) -> None:
    await User.objects.filter(pk=staff.pk).aupdate(is_active=False)
    staff.is_active = False
    plain = SpecToolset({_TOOL: CHANGE_EMAIL})
    agent = _agent(_args(), plain)
    parked = await agent.run("go", deps=AgentDeps(user=staff))

    answered = await _approve(agent, parked, staff)

    assert "refused the call" in _failed_with(answered)
    with pytest.raises(PrincipalUnavailable):
        await _agent(_args()).run("go", deps=AgentDeps(user=staff))


async def test_a_refused_impersonation_ends_the_run_though_the_policy_would_answer(
    staff: User, settings: Any
) -> None:
    settings.SERVICE_SPECS_IMPERSONATION_POLICY = "tests.impersonation_policy.may_impersonate"
    ann = await User.objects.aget(username="ann")
    impersonation_policy.ALLOWED.add((staff.pk, ann.pk))
    spec = CHANGE_EMAIL.derive(allow_impersonation=False)
    deps = AgentDeps(user=staff, principal=Impersonating(staff, ann))
    try:
        agent = _agent(_args(), SpecToolset({_TOOL: spec}))
        parked = await agent.run("go", deps=deps)
        answered = await agent.run(
            message_history=parked.all_messages(),
            deferred_tool_results=DeferredToolResults(
                approvals={call.tool_call_id: True for call in parked.output.approvals}
            ),
            deps=deps,
        )

        assert "refused the call" in _failed_with(answered)
        with pytest.raises(NotPermitted):
            await _agent(_args(), _served(spec)).run("go", deps=deps)
    finally:
        impersonation_policy.ALLOWED.clear()
        impersonation_policy.ASKED.clear()


class _NoSuchShelf(PermissionCheck):
    def has_permission(self, principal: Any, spec: Any) -> bool:
        return True

    def has_scope_permission(self, principal: Any, spec: Any, scope: Any) -> bool:
        return False


async def test_a_refused_collection_ends_the_run_though_the_policy_would_answer(
    staff: User,
) -> None:
    spec = ServiceSpec(
        service=_counting([]),
        collection_selector_spec=SelectorSpec(
            kind=SelectorKind.LIST,
            selector=lambda *, username: User.objects.filter(username=username),
            reads=Parameters.of(Parameter("username", "string", required=True)),
        ),
        permissions=[_NoSuchShelf()],
    )
    args = {"username": "ann"}
    agent = _agent(args, SpecToolset({_TOOL: spec}))
    parked = await agent.run("go", deps=AgentDeps(user=staff))

    answered = await _approve(agent, parked, staff)

    assert "refused the call" in _failed_with(answered)
    with pytest.raises(PermissionCheckDenied) as refused:
        await _agent(args, _served(spec)).run("go", deps=AgentDeps(user=staff))
    assert refused.value.stage == "scope"


@pytest.mark.parametrize(
    "spec",
    [
        CHANGE_EMAIL.derive(preconditions=[_broken]),
        CHANGE_EMAIL.derive(
            instance_selector_spec=replace(CHANGE_EMAIL.instance_selector_spec, selector=_broken)
        ),
    ],
    ids=["precondition", "selector"],
)
async def test_an_unexpected_error_in_the_check_ends_the_run(
    staff: User, spec: ServiceSpec
) -> None:
    """Without the check the policy hands the same error to the model as a failed result."""
    agent = _agent(_args(), SpecToolset({_TOOL: spec}))
    parked = await agent.run("go", deps=AgentDeps(user=staff))

    answered = await _approve(agent, parked, staff)

    assert "failed and returned no result" in _failed_with(answered)
    with pytest.raises(RuntimeError, match="The directory is down."):
        await _agent(_args(), _served(spec)).run("go", deps=AgentDeps(user=staff))


async def test_the_service_s_own_refusal_comes_only_after_the_person_is_asked(
    staff: User,
) -> None:
    def refuses(**pool: Any) -> None:
        raise ServiceError("The mail server will not take it.")

    agent = _agent(_args(), _served(CHANGE_EMAIL.derive(service=refuses)))

    parked = await agent.run("go", deps=AgentDeps(user=staff))
    assert isinstance(parked.output, DeferredToolRequests)
    result = await _approve(agent, parked, staff)

    assert _failed_with(result) == "The mail server will not take it."


async def test_the_provider_the_lookup_and_the_preconditions_run_once_more_each_time(
    staff: User,
) -> None:
    ran: list[str] = []

    def found(*, username: str) -> Any:
        ran.append("selector")
        return find_account(username=username)

    def provided(*, user: Any) -> dict[str, Any]:
        ran.append("provider")
        return {}

    def open_(*, instance: Any) -> None:
        ran.append("precondition")
        still_open(instance=instance)

    spec = CHANGE_EMAIL.derive(
        instance_selector_spec=replace(CHANGE_EMAIL.instance_selector_spec, selector=found),
        preconditions=[open_],
        kwargs=provided,
    )
    agent = _agent(_args(), _served(spec))

    parked = await agent.run("go", deps=AgentDeps(user=staff))
    once = list(ran)
    ran.clear()
    await _approve(agent, parked, staff)

    assert sorted(once) == ["precondition", "provider", "selector"]
    # The check again, then the call itself.
    assert ran == once * 2


async def test_everything_is_checked_again_after_approval(staff: User) -> None:
    agent = _agent(_args())
    parked = await agent.run("go", deps=AgentDeps(user=staff))
    await User.objects.filter(username="ann").aupdate(is_active=False)

    result = await _approve(agent, parked, staff)

    assert _failed_with(result) == "This account is closed."
    assert await _email() == "ann@example.com"


async def test_the_call_still_checks_what_the_validator_never_saw(staff: User) -> None:
    await sync_to_async(User.objects.filter(username="ann").update)(is_active=False)

    with pytest.raises(ToolFailed, match=r"^This account is closed\.$"):
        await toolset.call_tool(_TOOL, _args(), ctx_for(staff), None)


async def test_the_second_toolset_needs_the_served_one_s_exception_map(staff: User) -> None:
    spec = CHANGE_EMAIL.derive(preconditions=[_held])
    options: dict[str, Any] = {"exception_map": {_Held: _answer_held}}
    without = _checked(spec, SpecToolset({_TOOL: check_only(spec)}), **options)

    result = await _agent(_args(), _served(spec, **options)).run("go", deps=AgentDeps(user=staff))

    assert _failed_with(result) == "This account is on hold."
    with pytest.raises(_Held):
        await _agent(_args(), without).run("go", deps=AgentDeps(user=staff))


async def test_a_handler_that_returns_lets_the_call_through_to_the_person(staff: User) -> None:
    spec = CHANGE_EMAIL.derive(preconditions=[_held])
    served = _served(spec, exception_map={_Held: str})

    result = await _agent(_args(), served).run("go", deps=AgentDeps(user=staff))

    assert isinstance(result.output, DeferredToolRequests)


async def test_the_second_toolset_needs_the_served_one_s_server_arguments(staff: User) -> None:
    options: dict[str, Any] = {
        "tool_server_arguments": {_TOOL: ServerArguments(values={"username": "ann"})}
    }
    without = _checked(CHANGE_EMAIL, SpecToolset({_TOOL: check_only(CHANGE_EMAIL)}), **options)
    args = {"email": _NEW}

    result = await _agent(args, _served(CHANGE_EMAIL, **options)).run(
        "go", deps=AgentDeps(user=staff)
    )
    unbound = await _agent(args, without, retry_args=_args()).run("go", deps=AgentDeps(user=staff))

    assert isinstance(result.output, DeferredToolRequests)
    # Asked for the name the server answers, which the served tool does not offer.
    first = _parts(unbound, ToolReturnPart | RetryPromptPart)[0]
    assert getattr(first, "outcome", "retried") == "retried"
    assert "username" in str(first.content)


def test_a_grant_of_the_project_s_own_has_to_name_the_check_spec(staff: User) -> None:
    caller, check = User.objects.create(username="caller"), check_only(CHANGE_EMAIL)

    with pytest.raises(PermissionCheckDenied):
        dispatch(check, principal=caller, arguments=_args())
    with pytest.raises(NotPermitted, match="grant"):
        dispatch(check, principal=caller, arguments=_args(), grant=Grant(CHANGE_EMAIL, caller))
    dispatch(check, principal=caller, arguments=_args(), grant=Grant(check, caller))

    assert User.objects.get(username="ann").email == "ann@example.com"


@pytest.mark.parametrize("is_async", [False, True], ids=["sync", "async"])
async def test_a_validator_the_tool_already_has_is_called_first(
    staff: User, is_async: bool
) -> None:
    calls: list[tuple[Any, dict[str, Any]]] = []

    def existing(ctx: Any, **arguments: Any) -> None:
        calls.append((ctx, arguments))
        raise ToolFailed("The first check refused.")

    ctx = ctx_for(staff)
    [tool] = (await toolset.get_tools(ctx)).values()
    tool = replace(tool, args_validator_func=sync_to_async(existing) if is_async else existing)
    checked = checked_first(tool, SpecToolset({_TOOL: check_only(CHANGE_EMAIL)}))

    with pytest.raises(ToolFailed, match=r"^The first check refused\.$"):
        await checked.args_validator_func(ctx, **_args())
    assert calls == [(ctx, _args())]


async def test_a_run_not_offered_the_tool_is_left_alone(staff: User) -> None:
    class Hidden(type(toolset)):
        async def is_tool_listed(self, name: str, ctx: Any) -> bool:
            return False

    served = Hidden({_TOOL: CHANGE_EMAIL})

    assert await served.get_tools(ctx_for(staff)) == {}
