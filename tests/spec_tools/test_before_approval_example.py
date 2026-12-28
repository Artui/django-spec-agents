from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest
from asgiref.sync import sync_to_async
from django.contrib.auth.models import User
from pydantic_ai import Agent, DeferredToolRequests, DeferredToolResults, ToolFailed
from pydantic_ai.messages import RetryPromptPart, ToolReturnPart

from django_spec_agents import AgentDeps, ToolGuard, ToolGuardConfig, ToolRegistry
from django_spec_agents.spec_tools import SpecToolset
from django_spec_agents.testing import tool_calling_model
from docs.examples.before_approval import CLOSE_ACCOUNT, AccountsToolset, toolset
from tests.spec_tools.test_spec_toolset import ctx_for

pytestmark = pytest.mark.django_db(transaction=True)

_REASON = "This is an administrator's account, and an administrator closes it by hand."


@pytest.fixture
def staff() -> User:
    User.objects.create(username="root", is_superuser=True)
    User.objects.create(username="ann")
    return User.objects.create(username="staff", is_staff=True)


def _agent(username: str, served: SpecToolset = toolset, **kwargs: Any) -> Agent[Any, Any]:
    return Agent(
        tool_calling_model("close_account", {"username": username}, **kwargs),
        deps_type=AgentDeps,
        output_type=[str, DeferredToolRequests],
        toolsets=[served],
        capabilities=[ToolGuard(ToolRegistry(), config=ToolGuardConfig(enabled=True))],
    )


def _parts(result: Any, kind: Any) -> list[Any]:
    return [
        part
        for message in result.all_messages()
        for part in message.parts
        if isinstance(part, kind)
    ]


async def test_a_refused_call_never_asks_the_person(staff: User) -> None:
    """Without the check the same call parks, and is refused only once approved."""
    plain = SpecToolset({"close_account": CLOSE_ACCOUNT}, docstring_descriptions=True)

    asked = await _agent("root", plain).run("go", deps=AgentDeps(user=staff))
    refused = await _agent("root").run("go", deps=AgentDeps(user=staff))

    assert isinstance(asked.output, DeferredToolRequests)
    assert refused.output == "done"
    [part] = _parts(refused, ToolReturnPart)
    assert (part.outcome, part.content) == ("failed", _REASON)


async def test_a_call_the_check_lets_through_still_asks(staff: User) -> None:
    result = await _agent("ann").run("go", deps=AgentDeps(user=staff))

    assert isinstance(result.output, DeferredToolRequests)
    assert [call.tool_name for call in result.output.approvals] == ["close_account"]


async def test_a_wrong_argument_is_handed_back_before_the_person_is_asked(staff: User) -> None:
    agent = _agent("nan", retry_args={"username": "ann"})

    result = await agent.run("go", deps=AgentDeps(user=staff))

    # A tool return marked "retried", or a retry prompt on an older pydantic-ai.
    [retry] = _parts(result, ToolReturnPart | RetryPromptPart)
    assert getattr(retry, "outcome", "retried") == "retried"
    assert "No account is called nan. Ask the user which one they mean." in str(retry.content)
    assert isinstance(result.output, DeferredToolRequests)
    assert [call.args for call in result.output.approvals] == [{"username": "ann"}]


async def test_a_caller_the_spec_refuses_learns_nothing_from_the_check(staff: User) -> None:
    ann = await User.objects.aget(username="ann")

    for username in ("root", "nan"):
        result = await _agent(username).run("go", deps=AgentDeps(user=ann))
        assert isinstance(result.output, DeferredToolRequests)


async def test_the_check_runs_again_once_the_person_approves(staff: User) -> None:
    agent = _agent("ann")
    parked = await agent.run("go", deps=AgentDeps(user=staff))
    await User.objects.filter(username="ann").aupdate(is_superuser=True)

    result = await agent.run(
        message_history=parked.all_messages(),
        deferred_tool_results=DeferredToolResults(
            approvals={call.tool_call_id: True for call in parked.output.approvals}
        ),
        deps=AgentDeps(user=staff),
    )

    [part] = _parts(result, ToolReturnPart)
    assert (part.outcome, part.content) == ("failed", _REASON)


async def test_the_service_still_refuses_a_call_the_check_did_not_see(staff: User) -> None:
    with pytest.raises(ToolFailed) as refused:
        await toolset.call_tool("close_account", {"username": "root"}, ctx_for(staff), None)

    assert refused.value.message == _REASON
    await toolset.call_tool("close_account", {"username": "ann"}, ctx_for(staff), None)
    assert not (await User.objects.aget(username="ann")).is_active


async def test_an_argument_left_out_is_left_to_the_call(staff: User) -> None:
    tools = await toolset.get_tools(ctx_for(staff))

    assert await tools["close_account"].args_validator_func(ctx_for(staff)) is None


@pytest.mark.parametrize("is_async", [False, True], ids=["sync", "async"])
async def test_a_validator_the_tool_already_has_is_called_first(
    staff: User, is_async: bool
) -> None:
    calls: list[tuple[Any, dict[str, Any]]] = []

    def existing(ctx: Any, **arguments: Any) -> None:
        calls.append((ctx, arguments))
        raise ToolFailed("The first check refused.")

    class Checked(SpecToolset):
        async def get_tools(self, ctx: Any) -> Any:
            validator = sync_to_async(existing) if is_async else existing
            return {
                name: replace(tool, args_validator_func=validator)
                for name, tool in (await super().get_tools(ctx)).items()
            }

    class Both(AccountsToolset, Checked):
        """The recipe's check over one the tool came with."""

    served = Both({"close_account": CLOSE_ACCOUNT}, docstring_descriptions=True)
    ctx = ctx_for(staff)
    tools = await served.get_tools(ctx)

    with pytest.raises(ToolFailed, match=r"^The first check refused\.$"):
        await tools["close_account"].args_validator_func(ctx, username="root")
    assert calls == [(ctx, {"username": "root"})]


async def test_a_run_not_offered_the_tool_is_left_alone(staff: User) -> None:
    class Hidden(AccountsToolset):
        async def is_tool_listed(self, name: str, ctx: Any) -> bool:
            return False

    served = Hidden({"close_account": CLOSE_ACCOUNT}, docstring_descriptions=True)

    assert await served.get_tools(ctx_for(staff)) == {}
