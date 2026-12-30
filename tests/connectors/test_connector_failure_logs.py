from __future__ import annotations

import logging
from typing import Any

import pytest
from asgiref.sync import sync_to_async
from pydantic_ai import Agent
from pydantic_ai.models.function import FunctionModel
from pydantic_ai.toolsets import AbstractToolset, FunctionToolset

from django_spec_agents import AgentConfig, AgentDeps, build_agent
from django_spec_agents.connectors import ApprovedTool, ConnectorLimits, connector_toolsets
from django_spec_agents.connectors.connector_toolset import ConnectorToolset
from django_spec_agents.registry.tool_registry import ToolRegistry
from tests.connectors.conftest import request_as
from tests.connectors.raise_quoting_a_key import DESCRIBED, KEY, raise_quoting_a_key
from tests.connectors.test_connector_call_recheck import _last_return, _Rows
from tests.connectors.test_connector_call_recheck import _run as _run_between
from tests.connectors.test_connector_toolset import (
    CALLS,
    _approved,
    _Script,
    _Store,
    wire,  # noqa: F401
)

_LEFT = "its server could not be reached, or it is not signed in"


class _Failing(FunctionToolset[Any]):
    """Raises, quoting a key, at the one step it is told to."""

    def __init__(self, fail_on: str) -> None:
        super().__init__([])
        self.fail_on = fail_on

    async def for_run(self, ctx: Any) -> AbstractToolset[Any]:
        if self.fail_on == "resolving its credential":
            raise_quoting_a_key()
        return self

    async def __aenter__(self) -> Any:
        if self.fail_on == "connecting":
            raise_quoting_a_key()
        return await super().__aenter__()

    async def get_tools(self, ctx: Any) -> Any:
        if self.fail_on == "listing its tools":
            raise_quoting_a_key()
        return await super().get_tools(ctx)


class _UnreadableStore(_Store):
    async def get(self, connector: Any, user: Any) -> str:
        raise_quoting_a_key()


class _BrokenOnRecheck(_Store):
    broken = False

    async def get(self, connector: Any, user: Any) -> str:
        if self.broken:
            raise_quoting_a_key()
        return "token"


def _only_record(caplog: pytest.LogCaptureFixture, words: str) -> logging.LogRecord:
    """The one record holding `words`, with nothing a handler formats holding the key."""
    [record] = [r for r in caplog.records if words in r.getMessage()]
    assert KEY not in logging.Formatter().format(record)
    assert (record.exc_info, record.exc_text, record.stack_info) == (None, None, None)
    return record


def _wrapping(fail_on: str) -> ConnectorToolset:
    return ConnectorToolset(
        _Failing(fail_on),
        connector_id="7",
        prefix="remote",
        host="mcp.example.com",
        allowed=frozenset({"echo"}),
        approved=frozenset({ApprovedTool(name="echo", schema_hash="stale")}),
        always_allowed=frozenset(),
        claimed=frozenset(),
        limits=ConnectorLimits(),
    )


@pytest.mark.parametrize("during", ["resolving its credential", "connecting", "listing its tools"])
async def test_a_connector_that_leaves_a_run_is_logged_without_what_the_error_says(
    during: str, caplog: pytest.LogCaptureFixture
) -> None:
    script = _Script()

    result = await Agent(FunctionModel(script), toolsets=[_wrapping(during)]).run("go")

    assert result.output == "done"
    assert script.offered == [{}]
    assert f"`remote__echo`: {_LEFT}" in script.instructions[0]
    assert KEY not in script.instructions[0]
    record = _only_record(caplog, "left the run")
    assert record.levelno == logging.WARNING
    assert record.getMessage() == (
        f"Connector 7 (mcp.example.com) left the run: {during} failed: {DESCRIBED}."
    )


@pytest.mark.django_db(transaction=True)
async def test_a_credential_the_store_cannot_read_is_logged_without_what_the_error_says(
    member: Any, caplog: pytest.LogCaptureFixture
) -> None:
    connector = await _approved(["echo"])
    script = _Script()
    build = lambda: connector_toolsets(  # noqa: E731
        _Rows(), request_as(member), _UnreadableStore(), claimed=()
    )
    config = AgentConfig(model=FunctionModel(script), toolsets=await sync_to_async(build)())

    result = await build_agent(ToolRegistry(), config).run("go", deps=AgentDeps(user=member))

    assert result.output == "done"
    assert f"`remote__echo`: {_LEFT}" in script.instructions[0]
    assert KEY not in script.instructions[0]
    assert _only_record(caplog, "left the run").getMessage() == (
        f"Connector {connector.pk} (mcp.example.com) left the run: "
        f"resolving its credential failed: {DESCRIBED}."
    )


@pytest.mark.django_db(transaction=True)
async def test_a_check_that_raises_before_a_call_is_logged_without_what_the_error_says(
    member: Any, caplog: pytest.LogCaptureFixture
) -> None:
    connector = await _approved(["echo"], always_allowed_tools=["echo"])
    store = _BrokenOnRecheck()

    async def break_the_store() -> None:
        store.broken = True

    result = await _run_between(member, _Rows(), store, break_the_store)

    assert CALLS == ["first"]
    assert _last_return(result).content == (
        "remote__echo was not called, and its server was sent nothing. Its connector left this "
        "run: whether the user may still use it could not be checked. Do not call it again; tell "
        "the user."
    )
    record = _only_record(caplog, "could not be checked")
    assert record.levelno == logging.WARNING
    assert record.getMessage() == (
        f"Whether connector {connector.pk} (mcp.example.com) may still be called could not be "
        f"checked: {DESCRIBED}."
    )
