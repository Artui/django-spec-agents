from __future__ import annotations

from typing import Any

import pytest

from django_spec_agents.connectors import ApprovedTool, connector_can_always_allow
from tests.connectors.conftest import request_as
from tests.connectors.testapp.models import PersonalAndTeamPolicy, TenantConnector

TOOL = ApprovedTool("echo", "a", read_only=True)


class _ByName(PersonalAndTeamPolicy):
    def __init__(self, answer: Any) -> None:
        self.answer = answer
        self.asked: list[Any] = []

    def can_write(self, request: Any, connector: Any) -> bool:
        raise AssertionError("asked `can_write`")

    def can_always_allow(self, request: Any, connector: Any, tool_name: str) -> Any:
        self.asked.append((request, connector, tool_name))
        return self.answer


class _ByTool(_ByName):
    def can_always_allow(self, request: Any, connector: Any, tool_name: str) -> Any:
        raise AssertionError("asked `can_always_allow`")

    def can_always_allow_tool(self, request: Any, connector: Any, tool: ApprovedTool) -> Any:
        self.asked.append((request, connector, tool))
        return self.answer


@pytest.mark.parametrize(("answer", "said"), [(True, True), (False, False), (None, False)])
@pytest.mark.parametrize(("policy_type", "asked"), [(_ByName, "echo"), (_ByTool, TOOL)])
def test_the_policy_is_asked_the_one_question_it_answers(
    policy_type: type[_ByName], asked: Any, answer: Any, said: bool
) -> None:
    policy, request = policy_type(answer), request_as(None)
    connector = TenantConnector(name="remote")

    assert connector_can_always_allow(policy, request, connector, TOOL) is said

    [(seen_request, seen_connector, tool)] = policy.asked
    assert seen_request is request
    assert seen_connector is connector
    assert tool is asked
