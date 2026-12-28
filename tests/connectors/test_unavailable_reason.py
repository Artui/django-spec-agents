from __future__ import annotations

from typing import Any

import pytest

from django_spec_agents.connectors import (
    ConnectorCallAnswer,
    connector_toolsets,
)
from django_spec_agents.connectors.recheck_call import recheck_call
from tests.connectors.conftest import request_as
from tests.connectors.test_connector_call_recheck import (
    _last_return,
    _ReadOnce,
    _Rows,
    _run,
    _sets,
    _Store,
    sent,
)
from tests.connectors.test_connector_toolset import CALLS, _approved, wire
from tests.connectors.testapp.models import TenantConnector

__all__ = ["sent", "wire"]

NOT_APPROVED = "This service hasn't been approved"
MAY_NOT = "the user may no longer use it"


class _Reasons(_Rows):
    """Gives the reason kept under a connector's name, and records which rows it is asked about."""

    def __init__(self, reasons: dict[str, Any]) -> None:
        super().__init__()
        self.reasons = reasons
        self.asked: list[str] = []

    def unavailable_reason(self, request: Any, connector: TenantConnector) -> Any:
        self.asked.append(connector.name)
        return self.reasons.get(connector.name)


class _ReasonsReadOnce(_ReadOnce, _Reasons):
    def __init__(self, reasons: dict[str, Any]) -> None:
        _Reasons.__init__(self, reasons)
        self.rows = None


class _ReasonsAndRecheck(_Reasons):
    def recheck_call(self, request: Any, connector: Any, tool_name: str) -> ConnectorCallAnswer:
        return ConnectorCallAnswer.GO


def _saved(name: str, **fields: Any) -> TenantConnector:
    return TenantConnector.objects.create(name=name, url="https://mcp.example.com/", **fields)


@pytest.mark.parametrize("reason", [NOT_APPROVED, ""], ids=["text", "empty"])
def test_a_run_leaves_out_a_connector_with_a_reason_and_asks_once_per_enabled_one(
    member: Any, reason: str
) -> None:
    _saved("refused")
    kept = _saved("kept")
    _saved("off", enabled=False)
    policy = _Reasons({"refused": reason})

    toolsets = connector_toolsets(policy, request_as(member), _Store(), claimed=())

    assert [toolset.id for toolset in toolsets] == [f"connector-{kept.pk}"]
    assert policy.asked == ["refused", "kept"]


@pytest.mark.parametrize("policy", [_Reasons({}), _Rows()], ids=["none", "no-method"])
def test_without_a_reason_a_run_keeps_every_connector(member: Any, policy: _Rows) -> None:
    first, second = _saved("first"), _saved("second")

    toolsets = connector_toolsets(policy, request_as(member), _Store(), claimed=())

    assert [t.id for t in toolsets] == [f"connector-{first.pk}", f"connector-{second.pk}"]


class _Broken(_Rows):
    def unavailable_reason(self, request: Any, connector: Any) -> str | None:
        raise LookupError("no company")


def test_a_reason_that_cannot_be_read_fails_the_build_of_the_run(member: Any) -> None:
    _saved("remote")

    with pytest.raises(LookupError, match="no company"):
        connector_toolsets(_Broken(), request_as(member), _Store(), claimed=())


@pytest.mark.parametrize("policy_type", [_Reasons, _ReasonsReadOnce, _ReasonsAndRecheck])
@pytest.mark.django_db(transaction=True)
async def test_a_reason_given_during_a_run_refuses_the_next_call_and_is_not_told(
    member: Any, sent: list[str], policy_type: type[_Reasons]
) -> None:
    await _approved(["echo"], always_allowed_tools=["echo"])
    policy = policy_type({})

    result = await _run(member, policy, _Store(), _sets(policy, reasons={"remote": NOT_APPROVED}))

    assert CALLS == ["first"]
    assert len([body for body in sent if "tools/call" in body]) == 1
    refusal = _last_return(result)
    assert refusal.outcome == "failed"
    assert MAY_NOT in str(refusal.content)
    assert NOT_APPROVED not in str(result.all_messages())


def test_the_check_before_a_call_asks_about_the_row_as_it_is_stored(member: Any) -> None:
    connector = _saved("before", always_allowed_tools=["echo"])
    TenantConnector.objects.update(name="after")
    policy = _Reasons({"after": NOT_APPROVED})

    answer = recheck_call(policy, request_as(member), connector, "echo")

    assert answer == (ConnectorCallAnswer.REFUSE, MAY_NOT)
    assert policy.asked == ["after"]
