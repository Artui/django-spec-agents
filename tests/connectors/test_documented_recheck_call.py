from __future__ import annotations

import ast
import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from django.db.models import Q

from django_spec_agents.connectors import ApprovedTool, ConnectorCallAnswer
from django_spec_agents.connectors.recheck_call import recheck_call
from tests.connectors.conftest import request_as
from tests.connectors.testapp.models import TenantConnector

PAGE = (Path(__file__).parents[2] / "docs" / "connectors.md").read_text()

GO, ASK, REFUSE = ConnectorCallAnswer
REFUSED = (REFUSE, "the user may no longer use it")


def _documented_policy(method: str = "recheck_call") -> Any:
    """The page's model policy, with the optional `method` it shows further down added to it."""
    classes: list[type] = []
    for block in re.findall(r"^```python\n(.*?)^```", PAGE, re.M | re.S):
        if "class PersonalAndTeamPolicy" not in block:
            continue
        tree = ast.parse(block)
        tree.body = [
            node
            for node in tree.body
            if isinstance(node, ast.ImportFrom)
            or getattr(node, "name", "") == "PersonalAndTeamPolicy"
        ]
        found: dict[str, Any] = {"Connector": TenantConnector, "Q": Q}
        exec(compile(tree, "connectors.md", "exec"), found)  # noqa: S102
        classes.append(found["PersonalAndTeamPolicy"])
    [optional] = [found for found in classes if hasattr(found, method)]
    return type("PersonalAndTeamPolicy", (optional, classes[0]), {})()


def _connector(owner: Any) -> TenantConnector:
    return TenantConnector.objects.create(
        name="remote",
        url="https://mcp.example.com/",
        owner=owner,
        always_allowed_tools=["echo"],
    )


def test_the_pages_recheck_call_asks_for_own_and_team_connectors_and_refuses_anothers(
    member: Any, other: Any
) -> None:
    policy, request = _documented_policy(), request_as(member)

    assert recheck_call(policy, request, _connector(member), "echo") == (ASK, "")
    assert recheck_call(policy, request, _connector(None), "echo") == (ASK, "")
    assert recheck_call(policy, request, _connector(other), "echo") == REFUSED


@pytest.mark.parametrize("staff", [False, True], ids=["member", "staff"])
def test_the_pages_recheck_call_goes_on_only_where_the_policy_permits_always_allow(
    member: Any, staff: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    member.is_staff = staff
    policy, request = _documented_policy(), request_as(member)
    monkeypatch.setattr(policy, "can_always_allow", lambda *args: True)

    assert recheck_call(policy, request, _connector(member), "echo") == (GO, "")
    team = GO if staff else ASK
    assert recheck_call(policy, request, _connector(None), "echo") == (team, "")


@pytest.mark.parametrize(
    ("turned_on", "approved", "reason"),
    [
        (False, True, "Your company has turned connectors off"),
        (True, False, "This service hasn't been approved"),
        (True, True, None),
    ],
)
def test_the_pages_unavailable_reason_gives_the_two_reasons_it_names(
    turned_on: bool, approved: bool, reason: str | None
) -> None:
    services = SimpleNamespace(filter=lambda url: SimpleNamespace(exists=lambda: approved))
    company = SimpleNamespace(connectors_enabled=turned_on, approved_services=services)
    request = SimpleNamespace(user=SimpleNamespace(company=company))

    policy = _documented_policy("unavailable_reason")

    assert policy.unavailable_reason(request, TenantConnector(name="remote")) == reason


@pytest.mark.parametrize(("read_only", "admitted"), [(True, True), (False, False), (None, False)])
def test_the_pages_can_always_allow_tool_admits_only_a_tool_recorded_as_reading(
    member: Any, read_only: bool | None, admitted: bool
) -> None:
    policy, request = _documented_policy("can_always_allow_tool"), request_as(member)
    connector = _connector(member)
    connector.set_approved_tools([ApprovedTool("echo", "a", read_only=read_only)])
    connector.save()

    answer = GO if admitted else ASK
    assert recheck_call(policy, request, connector, "echo") == (answer, "")
