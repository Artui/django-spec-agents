from __future__ import annotations

from typing import Any

import pytest
from django.db.models import Value

from django_spec_agents.connectors import ConnectorCallAnswer
from django_spec_agents.connectors.recheck_call import recheck_call
from tests.connectors.conftest import request_as
from tests.connectors.testapp.models import PersonalAndTeamPolicy, TenantConnector

GO, ASK, REFUSE = ConnectorCallAnswer


class _Own(PersonalAndTeamPolicy):
    """Answers with `recheck_call` alone: any other question fails the test."""

    def __init__(self, answer: Any) -> None:
        self.answer = answer
        self.asked: list[tuple[Any, bool, str]] = []

    def visible(self, request: Any) -> Any:
        raise AssertionError("asked `visible`")

    def can_write(self, request: Any, connector: Any) -> bool:
        raise AssertionError("asked `can_write`")

    def recheck_call(self, request: Any, connector: Any, tool_name: str) -> Any:
        self.asked.append((connector.pk, connector.name, tool_name))
        return self.answer


def _connector(**fields: Any) -> TenantConnector:
    fields = {"always_allowed_tools": ["echo"], **fields}
    return TenantConnector.objects.create(name="remote", url="https://mcp.example.com/", **fields)


@pytest.mark.parametrize(
    ("said", "stored", "answer", "reason"),
    [
        (GO, ["echo"], GO, ""),
        (GO, [], ASK, ""),
        (ASK, ["echo"], ASK, ""),
        (REFUSE, ["echo"], REFUSE, "the user may no longer use it"),
        ("go", ["echo"], GO, ""),
    ],
    ids=["go", "go-but-taken-back", "ask", "refuse", "as-text"],
)
def test_a_policys_own_answer_stands_in_for_the_other_three(
    member: Any, said: Any, stored: list[str], answer: ConnectorCallAnswer, reason: str
) -> None:
    connector, policy = _connector(), _Own(said)
    TenantConnector.objects.update(name="renamed", always_allowed_tools=stored)

    assert recheck_call(policy, request_as(member), connector, "echo") == (answer, reason)

    assert policy.asked == [(connector.pk, "renamed", "echo")]
    assert connector.name == "remote"


def test_a_policys_own_answer_does_not_turn_a_connector_back_on(member: Any) -> None:
    connector, policy = _connector(), _Own(GO)
    TenantConnector.objects.update(enabled=False)

    answer = recheck_call(policy, request_as(member), connector, "echo")

    assert answer == (REFUSE, "it was turned off")
    assert policy.asked == []


@pytest.mark.parametrize("said", [True, None])
def test_an_answer_that_is_none_of_the_three_raises(member: Any, said: Any) -> None:
    with pytest.raises(ValueError, match="is not a valid ConnectorCallAnswer"):
        recheck_call(_Own(said), request_as(member), _connector(), "echo")


class _Annotating(PersonalAndTeamPolicy):
    def visible(self, request: Any) -> Any:
        return TenantConnector.objects.annotate(role=Value("editor"))

    def can_write(self, request: Any, connector: Any) -> bool:
        return connector.role == "editor"

    def can_always_allow(self, request: Any, connector: Any, tool_name: str) -> bool:
        return True


def test_the_row_read_again_keeps_what_the_policy_annotated(member: Any) -> None:
    connector = _connector()

    assert recheck_call(_Annotating(), request_as(member), connector, "echo") == (GO, "")


def test_the_default_check_reads_the_visible_rows_then_the_row_again(
    member: Any, django_assert_num_queries: Any
) -> None:
    connector, request = _connector(owner=member), request_as(member)

    with django_assert_num_queries(2):
        recheck_call(PersonalAndTeamPolicy(), request, connector, "echo")


def test_a_connector_the_user_cannot_see_is_refused_beside_one_they_can(
    member: Any, other: Any
) -> None:
    _connector(owner=member)
    theirs = _connector(owner=other)

    answer = recheck_call(PersonalAndTeamPolicy(), request_as(member), theirs, "echo")

    assert answer == (REFUSE, "the user can no longer see it")


def test_the_row_is_read_again_where_the_router_writes_not_where_it_was_loaded(
    member: Any, settings: Any
) -> None:
    connector = _connector()
    TenantConnector.objects.update(enabled=False)
    connector._state.db = "replica"

    class Router:
        def db_for_write(self, model: Any, **hints: Any) -> str:
            return "default"

    settings.DATABASE_ROUTERS = [Router()]

    answer = recheck_call(_Own(GO), request_as(member), connector, "echo")

    assert answer == (REFUSE, "it was turned off")
