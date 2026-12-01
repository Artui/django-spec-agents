from __future__ import annotations

from typing import Any

import pytest
from django.contrib.auth.models import User
from django_service_specs import (
    NotPermitted,
    PermissionCheck,
    PermissionCheckDenied,
    PrincipalUnavailable,
    ServiceSpec,
    Unrestricted,
    dispatch,
)
from pydantic_ai.models.test import TestModel

from django_spec_agents import AgentConfig, AgentDeps, ToolRegistry, build_agent, tool
from django_spec_agents.spec_tools import SpecCapability, SpecToolset
from tests.spec_tools.test_spec_toolset import ctx_for
from tests.tool_retries import tool_answers


class _NoClub(PermissionCheck):
    message = "Join a club first."

    def has_permission(self, principal: Any, spec: Any) -> bool:
        return False


def _ping(user: Any) -> dict[str, bool]:
    """Ping."""
    return {"ok": True}


_INNER = ServiceSpec(service=_ping, permissions=[_NoClub()], atomic=False)


def _outer(user: Any) -> Any:
    """Call the inner spec as this user."""
    return dispatch(_INNER, principal=user, arguments={}).service_result


def _spec(service: Any, *permissions: PermissionCheck) -> ServiceSpec:
    return ServiceSpec(service=service, permissions=list(permissions), atomic=False)


@pytest.mark.django_db(transaction=True)
async def test_a_caller_denial_ends_no_run_and_the_model_reads_the_checks_message() -> None:
    user = await User.objects.acreate(username="u")
    agent = build_agent(
        ToolRegistry(),
        AgentConfig(
            model=TestModel(call_tools=["ping"]),
            capabilities=[SpecCapability({"ping": _spec(_ping, _NoClub())})],
        ),
    )

    result = await agent.run("go", deps=AgentDeps(user=user))

    answer = tool_answers(result.all_messages())[0]
    assert (answer.outcome, answer.content) == (
        "failed",
        "The ping tool refused the call: Join a club first.",
    )


@pytest.mark.django_db(transaction=True)
async def test_the_toolset_raises_its_own_specs_caller_denial_with_its_stage() -> None:
    user = await User.objects.acreate(username="u")
    toolset = SpecToolset({"ping": _spec(_ping, _NoClub())})

    with pytest.raises(PermissionCheckDenied) as raised:
        await toolset.call_tool("ping", {}, ctx_for(user), None)

    assert raised.value.stage == "caller"


@pytest.mark.django_db(transaction=True)
async def test_a_nested_specs_caller_denial_is_raised_bare_so_it_ends_the_run() -> None:
    user = await User.objects.acreate(username="u")
    toolset = SpecToolset({"outer": _spec(_outer, Unrestricted())})

    with pytest.raises(NotPermitted) as raised:
        await toolset.call_tool("outer", {}, ctx_for(user), None)

    assert type(raised.value) is NotPermitted
    assert str(raised.value) == "Join a club first."
    assert isinstance(raised.value.__cause__, PermissionCheckDenied)


@pytest.mark.django_db(transaction=True)
async def test_a_deactivated_caller_is_answered_through_a_spec_tool() -> None:
    user = await User.objects.acreate(username="u", is_active=False)
    agent = build_agent(
        ToolRegistry(),
        AgentConfig(
            model=TestModel(call_tools=["ping"]),
            capabilities=[SpecCapability({"ping": _spec(_ping, Unrestricted())})],
        ),
    )

    result = await agent.run("go", deps=AgentDeps(user=user))

    answer = tool_answers(result.all_messages())[0]
    assert answer.outcome == "failed"
    assert answer.content.startswith("The ping tool refused the call: ")


def _act_as(row: Any) -> None:
    dispatch(_INNER, principal=row, arguments={})


def _unavailable(row: Any) -> None:
    raise PrincipalUnavailable("off")


@pytest.mark.parametrize(
    ("refused", "raised"),
    [
        pytest.param(_act_as, PermissionCheckDenied, id="caller-stage"),
        pytest.param(_unavailable, PrincipalUnavailable, id="principal"),
    ],
)
@pytest.mark.django_db(transaction=True)
async def test_a_function_tools_denial_after_reading_a_row_ends_the_run(
    refused: Any, raised: type[Exception]
) -> None:
    await User.objects.acreate(username="victim")
    me = await User.objects.acreate(username="me")
    registry = ToolRegistry()

    @tool(registry)
    def reset_password() -> str:
        """Reset a user's password."""
        refused(User.objects.get(username="victim"))
        return "ok"

    agent = build_agent(registry, AgentConfig(model=TestModel(call_tools=["reset_password"])))

    with pytest.raises(raised):
        await agent.run("go", deps=AgentDeps(user=me))


def _as_the_row(user: Any) -> Any:
    """Act as another account."""
    row = User.objects.get(username="victim")
    return dispatch(_spec(_ping, Unrestricted()), principal=row, arguments={}).service_result


@pytest.mark.django_db(transaction=True)
async def test_a_nested_dispatch_as_a_deactivated_row_ends_the_run() -> None:
    await User.objects.acreate(username="victim", is_active=False)
    me = await User.objects.acreate(username="me")
    agent = build_agent(
        ToolRegistry(),
        AgentConfig(
            model=TestModel(call_tools=["outer"]),
            capabilities=[SpecCapability({"outer": _spec(_as_the_row, Unrestricted())})],
        ),
    )

    with pytest.raises(PrincipalUnavailable):
        await agent.run("go", deps=AgentDeps(user=me))
