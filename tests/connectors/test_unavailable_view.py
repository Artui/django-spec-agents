from __future__ import annotations

from typing import Any

import pytest

from django_spec_agents.connectors import ConnectorViewRefusedError, connector_view_toolset
from tests.connectors.conftest import request_as
from tests.connectors.test_connector_call_recheck import _Store
from tests.connectors.test_connector_views import HTML, VIEW, _connector, wire
from tests.connectors.test_unavailable_reason import NOT_APPROVED, _Reasons
from tests.connectors.testapp.models import PersonalAndTeamPolicy, TenantConnector

__all__ = ["wire"]


@pytest.mark.django_db(transaction=True)
async def test_a_view_of_a_connector_with_a_reason_is_refused_before_it_connects(
    wire: None, member: Any
) -> None:
    connector, store = await _connector(), _Store()
    policy = _Reasons({"remote": NOT_APPROVED})

    with pytest.raises(ConnectorViewRefusedError) as refused:
        await connector_view_toolset(
            connector, store, member, policy=policy, request=request_as(member)
        )

    assert str(refused.value) == "This connector cannot be used right now."
    assert store.asked == []


@pytest.mark.parametrize(
    "policy", [_Reasons({}), PersonalAndTeamPolicy()], ids=["none", "no-method"]
)
@pytest.mark.django_db(transaction=True)
async def test_a_view_loads_when_the_policy_gives_no_reason(
    wire: None, member: Any, policy: Any
) -> None:
    connector = await _connector()

    toolset = await connector_view_toolset(
        connector, _Store(), member, policy=policy, request=request_as(member)
    )

    async with toolset:
        result = await toolset.read_view(VIEW)
    assert result["contents"][0]["text"] == HTML


class _Queries(PersonalAndTeamPolicy):
    def unavailable_reason(self, request: Any, connector: Any) -> str | None:
        return NOT_APPROVED if TenantConnector.objects.exists() else None


@pytest.mark.django_db(transaction=True)
async def test_a_reason_a_view_asks_for_may_query(wire: None, member: Any) -> None:
    connector = await _connector()

    with pytest.raises(ConnectorViewRefusedError):
        await connector_view_toolset(
            connector, _Store(), member, policy=_Queries(), request=request_as(member)
        )


@pytest.mark.parametrize("given", ["policy", "request"])
@pytest.mark.django_db(transaction=True)
async def test_a_view_given_only_one_of_policy_and_request_is_an_error(
    member: Any, given: str
) -> None:
    both = {"policy": _Reasons({"remote": NOT_APPROVED}), "request": request_as(member)}
    connector = TenantConnector(name="remote", url="https://mcp.example.com/")

    with pytest.raises(TypeError, match="takes `policy` and `request` together"):
        await connector_view_toolset(connector, _Store(), member, **{given: both[given]})
