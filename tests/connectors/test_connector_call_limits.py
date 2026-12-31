from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import pytest
from django_service_specs import Parameters, ServiceError
from pydantic_ai import RunContext, ToolFailed
from pydantic_ai.capabilities import AbstractCapability, WrapToolExecuteHandler
from pydantic_ai.exceptions import ToolFailedError
from pydantic_ai.messages import ToolCallPart, ToolReturnPart
from pydantic_ai.tools import ToolDefinition
from pydantic_ai_harness import CodeMode
from pydantic_core import to_json

from tests.connectors.test_connector_toolset import (
    _TOOLS,
    _approved,
    _Gate,
    _limited,
    _run,
    _Script,
    _serve,
    _texts,
    wire,  # noqa: F401 - the autouse fixture that serves the tools in process
)
from tests.connectors.testapp.models import TenantConnector
from tests.policy.audit.capturing_audit_logger import CapturingAuditLogger

# This module imports no name of the mark, so on a tree without it the assertions fail.
SLOW = "remote__slow"
BIG = "remote__big"
BOOK = "remote__book"
TOO_SLOW = (
    f"{SLOW} did not answer within this connector's 0.4 second deadline. Narrow the request and "
    "call again, or tell the user the server is slow."
)
TOO_BIG = (
    f"{BIG} produced a 4011 byte result, over this connector's 1000 byte ceiling. Narrow the "
    "request (add or tighten a filter, lower a limit, or select fewer fields) and call again. "
    "The result was not truncated: a partial payload would look complete."
)


def _book() -> dict[str, Any]:
    """Refuses in the words of our own deadline, so no reading of the text can pass."""
    raise ServiceError(TOO_SLOW)


class _ReadsTheMark(AbstractCapability[Any]):
    """A host's own code: what each failed call was marked with, from the wrapper of the call."""

    def __init__(self) -> None:
        self.read: list[tuple[str, str, str | None]] = []
        self.error_hook_ran = False

    async def wrap_tool_execute(
        self,
        ctx: RunContext[Any],
        *,
        call: ToolCallPart,
        tool_def: ToolDefinition,
        args: dict[str, Any],
        handler: WrapToolExecuteHandler,
    ) -> Any:
        try:
            return await handler(args)
        except (ToolFailedError, ToolFailed) as error:
            failed = error.__cause__ if isinstance(error, ToolFailedError) else error
            self.read.append((call.tool_name, type(error).__name__, getattr(failed, "limit", None)))
            raise

    async def on_tool_execute_error(
        self, ctx: RunContext[Any], *, error: Exception, **_: Any
    ) -> Any:
        self.error_hook_ran = True
        raise error


async def _run_all_three(
    member: Any, monkeypatch: pytest.MonkeyPatch, script: _Script, capabilities: Sequence[Any]
) -> tuple[Any, CapturingAuditLogger]:
    _serve(*_TOOLS, ("book", _book, Parameters.of(), "Book a room."))
    limits = _limited(call_timeout=0.4, max_result_bytes=1000)
    names = ["slow", "big", "book"]
    await _approved(names, always_allowed_tools=names)
    monkeypatch.setattr(TenantConnector, "connector_limits", limits)
    audit = CapturingAuditLogger()
    policy = _Gate(writes=True, always=True)
    result = await _run(script, member, policy=policy, audit=audit, capabilities=capabilities)
    return result, audit


def _one_call_each() -> _Script:
    return _Script([(SLOW, {})], [(BIG, {})], [(BOOK, {})])


@pytest.mark.django_db(transaction=True)
async def test_a_host_tells_a_time_limit_a_size_limit_and_a_refusal_apart(
    member: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    host = _ReadsTheMark()

    await _run_all_three(member, monkeypatch, _one_call_each(), [host])

    assert host.read == [
        (SLOW, "ToolFailedError", "call_timeout"),
        (BIG, "ToolFailedError", "max_result_bytes"),
        (BOOK, "ToolFailedError", None),
    ]
    assert not host.error_hook_ran


@pytest.mark.django_db(transaction=True)
async def test_what_the_model_and_the_audit_log_read_of_a_limit_is_its_message_alone(
    member: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    result, audit = await _run_all_three(member, monkeypatch, _one_call_each(), [])

    returned = [
        part
        for message in result.all_messages()
        for part in message.parts
        if isinstance(part, ToolReturnPart)
    ]
    slow, big, book = returned
    assert (slow.content, big.content) == (TOO_SLOW, TOO_BIG)
    assert TOO_SLOW in book.model_response_str()
    assert [(part.outcome, part.metadata) for part in returned] == [("failed", None)] * 3
    errors = [event.error for event in audit.events]
    assert errors[:2] == [f"ToolFailedError: {TOO_SLOW}", f"ToolFailedError: {TOO_BIG}"]


@pytest.mark.django_db(transaction=True)
async def test_a_call_from_a_code_mode_sandbox_is_told_apart_too(
    member: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    host = _ReadsTheMark()
    script = _Script(*([("run_code", {"code": f"await {name}()"})] for name in (SLOW, BIG, BOOK)))

    result, audit = await _run_all_three(member, monkeypatch, script, [host, CodeMode()])

    assert [read for read in host.read if read[0] != "run_code"] == [
        (SLOW, "ConnectorLimitError", "call_timeout"),
        (BIG, "ConnectorLimitError", "max_result_bytes"),
        (BOOK, "ToolFailed", None),
    ]
    errors = [event.error for event in audit.events if event.tool_name in (SLOW, BIG)]
    assert errors == [f"ConnectorLimitError: {TOO_SLOW}", f"ConnectorLimitError: {TOO_BIG}"]
    read_by_the_model = repr(result.all_messages())
    assert TOO_SLOW in read_by_the_model.replace("\\'", "'")
    assert TOO_BIG in read_by_the_model.replace("\\'", "'")
    assert "ConnectorLimitError" not in read_by_the_model


AT_LENGTH = "y" * 4000


def _book_at_length() -> dict[str, Any]:
    raise ServiceError(AT_LENGTH)


async def _refused_at_length(
    member: Any, monkeypatch: pytest.MonkeyPatch, ceiling: int, capabilities: Sequence[Any] = ()
) -> tuple[ToolReturnPart, CapturingAuditLogger, str]:
    """One call the server refuses in a long message: its return, the audit log and the history."""
    _serve(("book", _book_at_length, Parameters.of(), "Book a room."))
    await _approved(["book"], always_allowed_tools=["book"])
    monkeypatch.setattr(TenantConnector, "connector_limits", _limited(max_result_bytes=ceiling))
    audit = CapturingAuditLogger()
    result = await _run(
        _Script([(BOOK, {})]),
        member,
        policy=_Gate(writes=True, always=True),
        audit=audit,
        capabilities=capabilities,
    )
    [returned] = [
        part
        for message in result.all_messages()
        for part in message.parts
        if isinstance(part, ToolReturnPart)
    ]
    return returned, audit, repr(result.all_messages())


@pytest.mark.django_db(transaction=True)
async def test_a_refusal_over_the_ceiling_fails_without_the_servers_message(
    member: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    host = _ReadsTheMark()

    returned, audit, history = await _refused_at_length(member, monkeypatch, 1000, [host])

    assert AT_LENGTH not in history
    withheld = (
        f"The server refused the call to {BOOK}. Its message was 4059 bytes, over this "
        "connector's 1000 byte ceiling, so it is left out. Check the arguments before calling "
        "again, or tell the user."
    )
    assert (returned.content, returned.outcome) == (withheld, "failed")
    [event] = audit.events
    assert (event.success, event.error) == (False, f"ToolFailedError: {withheld}")
    assert host.read == [(BOOK, "ToolFailedError", "max_result_bytes")]


@pytest.mark.django_db(transaction=True)
async def test_a_refusal_is_withheld_only_past_the_ceiling(
    member: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    whole, _, _ = await _refused_at_length(member, monkeypatch, 100_000)
    size = len(to_json(whole.content))

    at, _, _ = await _refused_at_length(member, monkeypatch, size)
    over, _, _ = await _refused_at_length(member, monkeypatch, size - 1)

    assert AT_LENGTH in whole.content
    assert at.content == whole.content
    assert AT_LENGTH not in over.content


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(("ceiling", "whole"), [(10, False), (1000, True)])
async def test_a_call_the_protocol_rejects_is_held_to_the_ceiling_and_stays_a_retry(
    member: Any, monkeypatch: pytest.MonkeyPatch, ceiling: int, whole: bool
) -> None:
    def drop() -> dict[str, Any]:
        _serve()
        return {}

    _serve(("drop", drop, Parameters.of(), "Drop."), ("book", _book, Parameters.of(), "Book."))
    await _approved(["drop", "book"], always_allowed_tools=["drop", "book"])
    monkeypatch.setattr(TenantConnector, "connector_limits", _limited(max_result_bytes=ceiling))
    script = _Script([("remote__drop", {})], [(BOOK, {})])

    result = await _run(script, member, policy=_Gate(writes=True, always=True))

    texts = _texts(result).replace("\\'", "'")
    assert ("Unknown tool: 'book'" in texts) is whole
    assert (f"over this connector's {ceiling} byte ceiling" in texts) is not whole
    returns = [p for m in result.all_messages() for p in m.parts if isinstance(p, ToolReturnPart)]
    assert [part.outcome for part in returns] == ["success", "retried"]
