from __future__ import annotations

from typing import Any

import pytest
from django_service_specs import Parameters, ServiceError
from pydantic_ai import Agent
from pydantic_ai.messages import ModelMessage, ModelRequest, ToolReturnPart
from pydantic_ai.models.function import FunctionModel

from django_spec_agents import AgentDeps
from tests.connectors.test_connector_toolset import (
    _ECHO,
    CALLS,
    _approved,
    _Gate,
    _run,
    _Script,
    _serve,
    _toolsets,
    wire,  # noqa: F401 - the autouse fixture that serves the tools in process
)
from tests.policy.audit.capturing_audit_logger import CapturingAuditLogger

BOOK = "remote__book"
ECHO = "remote__echo"
ALWAYS = _Gate(writes=True, always=True)


def _book() -> dict[str, Any]:
    CALLS.append("book")
    raise ServiceError("the room is taken")


async def _refusing_connector() -> None:
    _serve(_ECHO, ("book", _book, Parameters.of(), "Book a room."))
    await _approved(["echo", "book"], always_allowed_tools=["echo", "book"])


def _answers(messages: list[ModelMessage], name: str) -> list[Any]:
    return [
        part
        for message in messages
        if isinstance(message, ModelRequest)
        for part in message.parts
        if getattr(part, "tool_name", None) == name
    ]


@pytest.mark.django_db(transaction=True)
async def test_a_call_the_server_refuses_is_failed_with_the_servers_message(member: Any) -> None:
    await _refusing_connector()
    audit = CapturingAuditLogger()

    result = await _run(_Script([(BOOK, {})]), member, policy=ALWAYS, audit=audit)

    [answer] = _answers(result.all_messages(), BOOK)
    assert isinstance(answer, ToolReturnPart)
    assert answer.outcome == "failed"
    assert "the room is taken" in answer.model_response_str()
    [event] = audit.events
    assert event.success is False
    assert (event.error or "").startswith("ToolFailedError: ")
    assert "the room is taken" in (event.error or "")


@pytest.mark.django_db(transaction=True)
async def test_a_server_that_refuses_twice_does_not_end_the_run(member: Any) -> None:
    await _refusing_connector()
    script = _Script([(BOOK, {})], [(BOOK, {})], "it is taken")
    # A bare agent: `build_agent`'s failure policy would convert a spent retry budget.
    agent = Agent(
        FunctionModel(script),
        toolsets=await _toolsets(member, policy=ALWAYS),
        deps_type=AgentDeps,
        retries=1,
    )

    result = await agent.run("go", deps=AgentDeps(user=member))

    assert result.output == "it is taken"
    assert CALLS == ["book", "book"]


@pytest.mark.django_db(transaction=True)
async def test_arguments_the_server_refuses_can_be_corrected_in_the_same_run(member: Any) -> None:
    await _refusing_connector()
    script = _Script([(ECHO, {"word": 1})], [(ECHO, {"word": "hi"})])

    result = await _run(script, member, policy=ALWAYS)

    refused, answered = _answers(result.all_messages(), ECHO)
    assert (refused.outcome, answered.outcome) == ("failed", "success")
    assert "Expected a string." in refused.model_response_str()
    assert CALLS == ["hi"]


@pytest.mark.django_db(transaction=True)
async def test_a_call_the_protocol_rejects_is_still_a_retry(member: Any) -> None:
    def drop_book() -> dict[str, Any]:
        _serve(_ECHO)
        return {}

    _serve(("drop", drop_book, Parameters.of(), "Drop."), ("book", _book, Parameters.of(), "Book."))
    await _approved(["drop", "book"], always_allowed_tools=["drop", "book"])
    audit = CapturingAuditLogger()

    await _run(_Script([("remote__drop", {})], [(BOOK, {})]), member, policy=ALWAYS, audit=audit)

    [_, event] = audit.events
    assert event.success is False
    assert (event.error or "").startswith("ToolRetryError: ")
    assert CALLS == []
