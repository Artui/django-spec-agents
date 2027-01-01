from __future__ import annotations

from typing import Any

import pytest
from pydantic_ai import DeferredToolRequests

from django_spec_agents.connectors import ApprovedTool, ConnectorCallAnswer, connector_toolsets
from django_spec_agents.connectors.recheck_call import recheck_call
from tests.connectors.conftest import request_as
from tests.connectors.test_connector_call_recheck import _run, _sets, _Store, _update
from tests.connectors.test_connector_toolset import (
    _TOOLS,
    CALLS,
    _approved,
    _serve,
    _store_read_only,
    wire,
)
from tests.connectors.testapp.models import PersonalAndTeamPolicy, TenantConnector

__all__ = ["wire"]

GO, ASK, _ = ConnectorCallAnswer


class _ByTool(PersonalAndTeamPolicy):
    """Reading tools only, asked by the tool: asked by its name alone, it fails the test."""

    def __init__(self) -> None:
        self.writes = True
        self.any_tool = False
        self.asked: list[tuple[str, str, bool | None]] = []

    def visible(self, request: Any) -> Any:
        return TenantConnector.objects.order_by("pk")

    def can_write(self, request: Any, connector: Any) -> bool:
        return self.writes

    def can_always_allow(self, request: Any, connector: Any, tool_name: str) -> bool:
        raise AssertionError("asked `can_always_allow`")

    def can_always_allow_tool(self, request: Any, connector: Any, tool: ApprovedTool) -> bool:
        self.asked.append((tool.name, tool.schema_hash, tool.read_only))
        return self.any_tool or tool.read_only is True


class _ByToolItself(_ByTool):
    def recheck_call(self, request: Any, connector: Any, tool_name: str) -> ConnectorCallAnswer:
        return GO


class _AsyncByTool(PersonalAndTeamPolicy):
    """Says no, but from an `async def`, whose coroutine is truthy."""

    def visible(self, request: Any) -> Any:
        return TenantConnector.objects.order_by("pk")

    def can_write(self, request: Any, connector: Any) -> bool:
        return True

    async def can_always_allow_tool(self, request: Any, connector: Any, tool: Any) -> bool:
        return False


class _ByName(PersonalAndTeamPolicy):
    """Admits every tool; written with the four methods alone."""

    def __init__(self) -> None:
        self.names: list[str] = []

    def can_always_allow(self, request: Any, connector: Any, tool_name: str) -> bool:
        self.names.append(tool_name)
        return True

    def can_write(self, request: Any, connector: Any) -> bool:
        return True


def _entry(schema_hash: str = "a", **fields: Any) -> dict[str, Any]:
    return {"name": "echo", "schema_hash": schema_hash, **fields}


def _saved(*approved: dict[str, Any]) -> TenantConnector:
    return TenantConnector.objects.create(
        name="remote",
        url="https://mcp.example.com/",
        approved_tools=list(approved),
        always_allowed_tools=["echo"],
    )


def _always_allowed(policy: Any, member: Any) -> frozenset[str]:
    """What a run built now always allows."""
    [toolset] = connector_toolsets(policy, request_as(member), _Store(), claimed=())
    return toolset.always_allowed


@pytest.mark.django_db(transaction=True)
async def test_a_run_asks_by_the_stored_tool_as_it_gathers_its_tools_and_before_each_call(
    member: Any,
) -> None:
    connector = await _approved(["echo"], always_allowed_tools=["echo"])
    [stored] = connector.get_approved_tools()
    policy = _ByTool()

    result = await _run(member, policy, _Store(), _sets(policy))

    assert CALLS == ["first", "second"]
    assert result.output == "done"
    assert policy.asked == [("echo", stored.schema_hash, True)] * 3


@pytest.mark.parametrize("now", [False, None], ids=["approved-as-writing", "nothing-recorded"])
@pytest.mark.django_db(transaction=True)
async def test_the_entry_stored_at_the_call_decides_not_the_one_the_run_began_with(
    member: Any, now: bool | None
) -> None:
    connector = await _approved(["echo"], always_allowed_tools=["echo"])

    async def approved_again() -> None:
        await _store_read_only(connector, echo=now)

    result = await _run(member, _ByTool(), _Store(), approved_again)

    assert CALLS == ["first"]
    assert isinstance(result.output, DeferredToolRequests)


@pytest.mark.django_db(transaction=True)
async def test_an_approval_removed_during_a_run_makes_the_next_call_ask(member: Any) -> None:
    await _approved(["echo"], always_allowed_tools=["echo"])
    policy = _ByTool()
    policy.any_tool = True

    result = await _run(member, policy, _Store(), _update(approved_tools=[]))

    assert CALLS == ["first"]
    assert isinstance(result.output, DeferredToolRequests)
    assert len(policy.asked) == 2


@pytest.mark.django_db(transaction=True)
async def test_a_yes_does_not_outlive_a_withdrawn_hint(member: Any) -> None:
    await _approved(["echo"], always_allowed_tools=["echo"])
    _serve(*_TOOLS, annotations={"readOnlyHint": False})

    result = await _run(member, _ByTool(), _Store(), _sets(None))

    assert CALLS == []
    assert isinstance(result.output, DeferredToolRequests)


def test_an_approval_that_recorded_nothing_is_asked_about_as_none(member: Any) -> None:
    connector, policy = _saved(_entry()), _ByTool()

    assert _always_allowed(policy, member) == frozenset()
    assert recheck_call(policy, request_as(member), connector, "echo") == (ASK, "")
    assert policy.asked == [("echo", "a", None)] * 2


def test_a_tool_with_no_stored_entry_asks_whatever_the_policy_would_say(member: Any) -> None:
    connector, policy = _saved({**_entry(read_only=True), "name": "other"}), _ByTool()
    policy.any_tool = True

    assert _always_allowed(policy, member) == frozenset()
    assert recheck_call(policy, request_as(member), connector, "echo") == (ASK, "")
    assert policy.asked == []


@pytest.mark.parametrize("order", [1, -1])
def test_a_name_stored_twice_is_admitted_only_when_each_entry_is(member: Any, order: int) -> None:
    entries = [_entry("old", read_only=True), _entry("new", read_only=False)][::order]
    connector, policy = _saved(*entries), _ByTool()

    assert _always_allowed(policy, member) == frozenset()
    assert recheck_call(policy, request_as(member), connector, "echo") == (ASK, "")


def test_a_caller_who_may_not_write_is_asked_and_the_policy_is_not(member: Any) -> None:
    connector, policy = _saved(_entry(read_only=True)), _ByTool()
    policy.writes = False

    assert _always_allowed(policy, member) == frozenset()
    assert recheck_call(policy, request_as(member), connector, "echo") == (ASK, "")
    assert policy.asked == []


def test_a_policys_own_recheck_stands_in_for_it_too(member: Any) -> None:
    connector, policy = _saved(_entry(read_only=True)), _ByToolItself()

    assert recheck_call(policy, request_as(member), connector, "echo") == (GO, "")
    assert policy.asked == []


def test_a_policy_without_it_is_asked_by_name_with_or_without_an_entry(member: Any) -> None:
    connector, policy = _saved(), _ByName()

    assert _always_allowed(policy, member) == {"echo"}
    assert recheck_call(policy, request_as(member), connector, "echo") == (GO, "")
    assert policy.names == ["echo", "echo"]


def test_an_async_tool_method_asks_and_leaves_nothing_to_warn_of(
    member: Any, recwarn: pytest.WarningsRecorder
) -> None:
    connector, policy = _saved(_entry()), _AsyncByTool()

    assert _always_allowed(policy, member) == frozenset()
    assert recheck_call(policy, request_as(member), connector, "echo") == (ASK, "")
    assert not [warning for warning in recwarn if "never awaited" in str(warning.message)]


@pytest.mark.django_db
def test_a_truthy_answer_of_the_tool_method_that_is_not_true_asks(member: Any) -> None:
    connector, policy = _saved(_entry(read_only=True)), _ByTool()
    policy.can_always_allow_tool = lambda request, connector, tool: "yes"

    assert _always_allowed(policy, member) == frozenset()
    assert recheck_call(policy, request_as(member), connector, "echo") == (ASK, "")
