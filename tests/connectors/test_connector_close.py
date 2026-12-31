from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

import anyio
import httpx2
import pytest
from pydantic_ai.toolsets import FunctionToolset

from django_spec_agents.connectors import ConnectorLimits, ConnectorToolset
from django_spec_agents.connectors.utils import ClientOwningToolset
from tests.connectors.raise_quoting_a_key import DESCRIBED, raise_quoting_a_key

_SAID = f"Connector 7 (mcp.example.com) did not close cleanly: {DESCRIBED}."


def _cancelled() -> None:
    raise asyncio.CancelledError


def _cancelled_in_a_group() -> None:
    raise BaseExceptionGroup("close", [asyncio.CancelledError(), RuntimeError()])


class _Session(FunctionToolset[Any]):
    def __init__(
        self, *, enter: Callable[[], Any] | None = None, leave: Callable[[], Any] | None = None
    ) -> None:
        super().__init__([])
        self.enter = enter
        self.leave = leave

    async def __aenter__(self) -> Any:
        if self.enter is not None:
            self.enter()
        return self

    async def __aexit__(self, *args: Any) -> bool | None:
        if self.leave is not None:
            self.leave()
        return None


class _Unclosable(httpx2.AsyncBaseTransport):
    """Raises, quoting a key, once it has been asked to close."""

    asked = False

    async def aclose(self) -> None:
        await anyio.lowlevel.checkpoint()
        self.asked = True
        raise_quoting_a_key()


class _CancelledClosing(httpx2.AsyncBaseTransport):
    async def aclose(self) -> None:
        raise asyncio.CancelledError


def _toolset(session: _Session, transport: httpx2.AsyncBaseTransport | None = None) -> Any:
    fields: dict[str, Any] = {
        "connector_id": "7",
        "prefix": "remote",
        "host": "mcp.example.com",
        "allowed": frozenset(),
        "approved": frozenset(),
        "always_allowed": frozenset(),
        "claimed": frozenset(),
        "limits": ConnectorLimits(),
    }
    if transport is None:
        return ConnectorToolset(session, **fields)
    client = httpx2.AsyncClient(transport=transport)
    return ClientOwningToolset(session, **fields, client=client)


async def test_a_session_that_fails_to_close_is_logged_and_does_not_raise(
    caplog: pytest.LogCaptureFixture,
) -> None:
    async with _toolset(_Session(leave=raise_quoting_a_key)):
        pass

    assert caplog.messages == [_SAID]


async def test_a_failed_close_does_not_replace_the_error_already_being_raised(
    caplog: pytest.LogCaptureFixture,
) -> None:
    raised = LookupError("the run's own")

    with pytest.raises(LookupError) as caught:
        async with _toolset(_Session(leave=raise_quoting_a_key)):
            raise raised

    assert caught.value is raised
    assert caplog.messages == [_SAID.replace("ValueError", "ValueError, LookupError")]


async def test_a_failed_close_does_not_end_a_cancellation() -> None:
    with pytest.raises(asyncio.CancelledError):
        async with _toolset(_Session(leave=raise_quoting_a_key)):
            raise asyncio.CancelledError


@pytest.mark.parametrize(
    ("leave", "raised"),
    [(_cancelled, asyncio.CancelledError), (_cancelled_in_a_group, BaseExceptionGroup)],
)
async def test_a_cancellation_during_the_close_propagates(
    leave: Callable[[], None], raised: type[BaseException], caplog: pytest.LogCaptureFixture
) -> None:
    transport = httpx2.MockTransport(lambda request: httpx2.Response(200))
    toolset = _toolset(_Session(leave=leave), transport)

    with pytest.raises(raised):
        async with toolset:
            pass

    assert toolset.client.is_closed
    assert caplog.messages == []


async def test_a_client_that_fails_to_close_is_logged_and_does_not_raise(
    caplog: pytest.LogCaptureFixture,
) -> None:
    transport = _Unclosable()

    async with _toolset(_Session(), transport):
        pass

    assert transport.asked
    assert caplog.messages == [_SAID]


async def test_a_cancellation_while_the_client_closes_propagates(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with pytest.raises(asyncio.CancelledError):
        async with _toolset(_Session(), _CancelledClosing()):
            pass

    assert caplog.messages == []


async def test_a_client_that_fails_to_close_does_not_replace_a_cancelled_entry(
    caplog: pytest.LogCaptureFixture,
) -> None:
    transport = _Unclosable()

    with pytest.raises(asyncio.CancelledError):
        async with _toolset(_Session(enter=_cancelled), transport):
            raise AssertionError

    assert transport.asked
    assert caplog.messages == [_SAID.replace("ValueError", "ValueError, CancelledError")]
