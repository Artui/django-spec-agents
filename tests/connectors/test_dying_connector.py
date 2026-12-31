from __future__ import annotations

import asyncio
import logging
from typing import Any

import pytest
from asgiref.sync import sync_to_async
from pydantic_ai.messages import ModelResponse
from pydantic_ai.models.function import AgentInfo, FunctionModel

from django_spec_agents import AgentConfig, AgentDeps, LoggingAuditLogger, build_agent
from django_spec_agents.connectors import connector_toolsets
from django_spec_agents.connectors.connector_http_client import connector_http_client
from django_spec_agents.policy.audit.types.audit_event import AuditEvent
from django_spec_agents.registry.tool_registry import ToolRegistry
from tests.connectors.conftest import request_as
from tests.connectors.dying_server import DyingServer
from tests.connectors.raise_quoting_a_key import KEY
from tests.connectors.test_connector_call_recheck import _last_return, _Rows
from tests.connectors.test_connector_toolset import (
    CALLS,
    URL,
    _approved,
    _Script,
    _Store,
    server_module,
    wire,  # noqa: F401
)

_CALL = [("remote__echo", {"word": "hi"})]


class _KillsFirst(_Script):
    """A model whose connector's server dies while it is choosing the call."""

    def __init__(self, server: DyingServer) -> None:
        super().__init__(_CALL, _CALL)
        self.server = server

    def __call__(self, messages: Any, info: AgentInfo) -> ModelResponse:
        self.server.die()
        return super().__call__(messages, info)


class _BothLoggers(LoggingAuditLogger):
    """The default log, and the records it was given."""

    def __init__(self) -> None:
        super().__init__("test_logger.dying")
        self.events: list[AuditEvent] = []

    def record(self, event: AuditEvent) -> None:
        self.events.append(event)
        super().record(event)


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("dies", ["before", "during"])
async def test_a_server_that_dies_around_a_call_leaves_the_run_able_to_finish(
    dies: str, member: Any, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    connector = await _approved(["echo"], always_allowed_tools=["echo"])
    await type(connector).objects.aupdate(url=f"{URL}?key={KEY}")
    caplog.set_level(logging.INFO)
    audit = _BothLoggers()
    with DyingServer(die_on=b"tools/call" if dies == "during" else None) as server:
        client = lambda policy: connector_http_client(policy, server.transport)  # noqa: E731
        monkeypatch.setattr(server_module, "connector_http_client", client)
        build = lambda: connector_toolsets(_Rows(), request_as(member), _Store(), claimed=())  # noqa: E731
        script = _KillsFirst(server) if dies == "before" else _Script(_CALL, _CALL)
        config = AgentConfig(
            model=FunctionModel(script), toolsets=await sync_to_async(build)(), audit_logger=audit
        )

        result = await build_agent(ToolRegistry(), config).run("go", deps=AgentDeps(user=member))

        assert server.dead
    assert result.output == "done"
    assert _last_return(result).outcome == "failed"
    assert CALLS == []
    said = f"Connector {connector.pk} (mcp.example.com) did not close cleanly: "
    [closing] = [r for r in caplog.records if r.getMessage().startswith(said)]
    assert (closing.levelno, closing.exc_info) == (logging.WARNING, None)
    # Twice: an unanswered call is a retry until the tool has none left.
    logged = [r.getMessage() for r in caplog.records if r.name == "test_logger.dying"]
    assert len(logged) == len(audit.events) == 2
    for event, line in zip(audit.events, logged, strict=True):
        name, message = str(event.error).split(": ", 1)
        assert f"error={name} args=" in line
        assert message
        assert message not in line
    log_the_key = {r.name for r in caplog.records if KEY in logging.Formatter().format(r)}
    assert log_the_key == {"httpx2"}


@pytest.mark.django_db(transaction=True)
async def test_a_run_cancelled_while_its_connector_closes_stays_cancelled(
    member: Any, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    await _approved(["echo"], always_allowed_tools=["echo"])
    with DyingServer(hold_close=True) as server:
        client = lambda policy: connector_http_client(policy, server.transport)  # noqa: E731
        monkeypatch.setattr(server_module, "connector_http_client", client)
        build = lambda: connector_toolsets(_Rows(), request_as(member), _Store(), claimed=())  # noqa: E731
        config = AgentConfig(
            model=FunctionModel(_Script(_CALL)), toolsets=await sync_to_async(build)()
        )
        agent = build_agent(ToolRegistry(), config)
        run = asyncio.ensure_future(agent.run("go", deps=AgentDeps(user=member)))
        assert await asyncio.to_thread(server.closing.wait, 30)

        run.cancel()
        with pytest.raises(asyncio.CancelledError):
            await run

    assert CALLS == ["hi"]
    assert "did not close cleanly" not in caplog.text
