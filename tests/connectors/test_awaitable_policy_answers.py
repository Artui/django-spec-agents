from __future__ import annotations

from typing import Any

import pytest

from django_spec_agents.connectors import (
    ConnectorCallAnswer,
    ConnectorUrlRefusedError,
    UrlPolicy,
    connector_toolsets,
)
from django_spec_agents.connectors.recheck_call import recheck_call
from tests.connectors.conftest import request_as
from tests.connectors.test_connector_call_recheck import _Store
from tests.connectors.testapp.models import TenantConnector

pytestmark = pytest.mark.django_db

GO, ASK, _ = ConnectorCallAnswer


class _Policy:
    """Admits every tool, by sync methods; an `async def` answers a truthy coroutine."""

    def visible(self, request: Any) -> Any:
        return TenantConnector.objects.order_by("pk")

    def new_connector(self, request: Any) -> Any:
        return TenantConnector()

    def can_write(self, request: Any, connector: Any) -> Any:
        return True

    def can_always_allow(self, request: Any, connector: Any, tool_name: str) -> Any:
        return True


class _AsyncWrite(_Policy):
    async def can_write(self, request: Any, connector: Any) -> bool:
        return True


class _AsyncAlwaysAllow(_Policy):
    async def can_always_allow(self, request: Any, connector: Any, tool_name: str) -> bool:
        return True


class _TruthyNotTrue(_Policy):
    def can_write(self, request: Any, connector: Any) -> Any:
        return 1

    def can_always_allow(self, request: Any, connector: Any, tool_name: str) -> Any:
        return "yes"


def _saved() -> TenantConnector:
    return TenantConnector.objects.create(
        name="remote",
        url="https://mcp.example.com/",
        approved_tools=[{"name": "echo", "schema_hash": "a"}],
        always_allowed_tools=["echo"],
    )


def _always_allowed(policy: Any, member: Any) -> frozenset[str]:
    """What a run built now always allows."""
    [toolset] = connector_toolsets(policy, request_as(member), _Store(), claimed=())
    return toolset.always_allowed


def _never_awaited(recwarn: pytest.WarningsRecorder) -> list[str]:
    return [str(w.message) for w in recwarn if "never awaited" in str(w.message)]


@pytest.mark.parametrize("policy", [_AsyncWrite, _AsyncAlwaysAllow])
def test_a_run_is_not_built_to_always_allow_on_an_awaitable(
    member: Any, recwarn: pytest.WarningsRecorder, policy: type[_Policy]
) -> None:
    _saved()

    assert _always_allowed(policy(), member) == frozenset()
    assert _never_awaited(recwarn) == []


@pytest.mark.parametrize("policy", [_AsyncWrite, _AsyncAlwaysAllow])
def test_a_call_asks_on_an_awaitable(
    member: Any, recwarn: pytest.WarningsRecorder, policy: type[_Policy]
) -> None:
    connector = _saved()

    assert recheck_call(policy(), request_as(member), connector, "echo") == (ASK, "")
    assert _never_awaited(recwarn) == []


def test_a_truthy_answer_that_is_not_true_still_admits(member: Any) -> None:
    connector, policy = _saved(), _TruthyNotTrue()

    assert _always_allowed(policy, member) == frozenset({"echo"})
    assert recheck_call(policy, request_as(member), connector, "echo") == (GO, "")


class _AsyncAddress(UrlPolicy):
    async def address_allowed(self, address: Any) -> bool:
        return True


def test_an_awaitable_address_allowed_admits_no_address(recwarn: pytest.WarningsRecorder) -> None:
    with pytest.raises(ConnectorUrlRefusedError):
        _AsyncAddress().check_url("https://127.0.0.1/")
    assert _never_awaited(recwarn) == []
