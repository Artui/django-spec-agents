from __future__ import annotations

import json
import logging
from dataclasses import replace
from typing import Any

import httpx2
import pytest
from asgiref.sync import sync_to_async
from django.core.handlers.asgi import ASGIHandler
from pydantic_ai import Agent
from pydantic_ai.models.function import FunctionModel
from pydantic_ai.toolsets import AbstractToolset, FunctionToolset, WrapperToolset

from django_spec_agents import AgentConfig, AgentDeps, build_agent
from django_spec_agents.connectors import ApprovedTool, ConnectorLimits, connector_toolsets
from django_spec_agents.connectors.connector_http_client import connector_http_client
from django_spec_agents.connectors.connector_toolset import ConnectorToolset
from django_spec_agents.connectors.snapshot_tool import snapshot_tool
from django_spec_agents.policy.audit.types.audit_event import AuditEvent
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
    server_module,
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


_FAILURES = "django_pydantic_agent.failure"


class _Refusing(httpx2.ASGITransport):
    """The server, but every tool call is answered with an error that quotes a key."""

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        asked = json.loads(await request.aread() or b"{}")
        if asked.get("method") != "tools/call":
            return await super().handle_async_request(request)
        error = {"code": -32000, "message": f"cannot reach https://api.example.com/?key={KEY}"}
        answer = {"jsonrpc": "2.0", "id": asked["id"], "error": error}
        return httpx2.Response(200, json=answer, request=request)


@pytest.mark.django_db(transaction=True)
async def test_a_call_its_server_fails_is_logged_without_what_the_error_says(
    member: Any, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _approved(["echo"], always_allowed_tools=["echo"])
    client = lambda policy: connector_http_client(policy, lambda: _Refusing(app=ASGIHandler()))  # noqa: E731
    monkeypatch.setattr(server_module, "connector_http_client", client)
    call = [("remote__echo", {"word": "hi"})]
    build = lambda: connector_toolsets(_Rows(), request_as(member), _Store(), claimed=())  # noqa: E731
    # Twice: a server's error is a retry until the tool has none left.
    config = AgentConfig(
        model=FunctionModel(_Script(call, call)), toolsets=await sync_to_async(build)()
    )

    result = await build_agent(ToolRegistry(), config).run("go", deps=AgentDeps(user=member))

    assert result.output == "done"
    assert not [r for r in caplog.records if KEY in logging.Formatter().format(r)]
    record = _only_record(caplog, "'remote__echo' failed")
    assert (record.name, record.levelno) == (_FAILURES, logging.ERROR)
    assert "ModelRetry" in record.getMessage()


class _Outer(WrapperToolset[Any]):
    """A host's own wrapper, which passes the connector's tools on."""


class _Renamed(WrapperToolset[Any]):
    async def get_tools(self, ctx: Any) -> Any:
        return {
            f"team_{name}": replace(tool, tool_def=replace(tool.tool_def, name=f"team_{name}"))
            for name, tool in (await super().get_tools(ctx)).items()
        }

    async def call_tool(self, name: str, tool_args: Any, ctx: Any, tool: Any) -> Any:
        return await super().call_tool(name.removeprefix("team_"), tool_args, ctx, tool)


def _broken() -> ConnectorToolset:
    """A connector whose one tool raises an ordinary error, called without asking."""

    def echo() -> str:
        raise_quoting_a_key()

    served: FunctionToolset[Any] = FunctionToolset([echo])
    return replace(
        _wrapping(""),
        wrapped=served,
        approved=frozenset({snapshot_tool(served.tools["echo"].tool_def)}),
        always_allowed=frozenset({"echo"}),
    )


@pytest.mark.parametrize(
    ("toolset", "offered"),
    [
        pytest.param(_broken(), "remote__echo", id="bare"),
        pytest.param(_Outer(_broken()), "remote__echo", id="wrapped"),
        pytest.param(_broken().prefixed("team"), "team_remote__echo", id="prefixed"),
        pytest.param(_Renamed(_broken()), "team_remote__echo", id="renamed"),
    ],
)
async def test_a_call_that_raises_is_logged_without_what_the_error_says(
    toolset: AbstractToolset[Any], offered: str, caplog: pytest.LogCaptureFixture
) -> None:
    config = AgentConfig(model=FunctionModel(_Script([(offered, {})])), toolsets=[toolset])

    result = await build_agent(ToolRegistry(), config).run("go", deps=AgentDeps(user=None))

    assert result.output == "done"
    assert KEY not in _last_return(result).content
    record = _only_record(caplog, "failed; the run continues")
    assert (record.name, record.levelno) == (_FAILURES, logging.ERROR)
    assert record.getMessage() == (
        f"django-spec-agents: tool {offered!r} failed; the run continues with a failed result: "
        f"{DESCRIBED}"
    )


class _BrokenAudit:
    def record(self, event: AuditEvent) -> None:
        raise OSError("disk full")


async def test_a_sink_that_raises_over_a_failed_call_does_not_log_what_its_error_says(
    caplog: pytest.LogCaptureFixture,
) -> None:
    script = _Script([("remote__echo", {})])
    config = AgentConfig(
        model=FunctionModel(script), toolsets=[_broken()], audit_logger=_BrokenAudit()
    )

    await build_agent(ToolRegistry(), config).run("go", deps=AgentDeps(user=None))

    [dropped] = [r for r in caplog.records if "event dropped" in r.getMessage()]
    logged = logging.Formatter().format(dropped)
    assert "disk full" in logged
    assert KEY not in logged
