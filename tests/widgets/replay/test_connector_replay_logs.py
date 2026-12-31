from __future__ import annotations

import logging
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic_ai.capabilities import AbstractCapability, PrepareTools
from pydantic_ai.toolsets import AbstractToolset, CombinedToolset, FunctionToolset, WrapperToolset

from django_spec_agents import AgentDeps
from django_spec_agents.connectors import snapshot_tool
from django_spec_agents.connectors.connector_toolset import ConnectorToolset
from django_spec_agents.policy.audit.types.audit_event import AuditEvent
from django_spec_agents.types.connector_metadata_key import CONNECTOR_METADATA_KEY
from django_spec_agents.widgets.actions.run_widget_action import run_widget_action
from django_spec_agents.widgets.offered_tools import offered_tools
from django_spec_agents.widgets.replay_tool_call import replay_tool_call
from django_spec_agents.widgets.types.replay_call import ReplayCall
from django_spec_agents.widgets.types.replay_mode import ReplayMode
from django_spec_agents.widgets.types.replay_status import ReplayStatus
from django_spec_agents.widgets.types.widget_scope import WidgetScope
from tests.connectors.raise_quoting_a_key import DESCRIBED, KEY, raise_quoting_a_key
from tests.connectors.test_connector_failure_logs import _Outer, _wrapping
from tests.policy.audit.capturing_audit_logger import CapturingAuditLogger

_REPLAY = "django_spec_agents.widgets.replay_tool_call"
_UNRUN = "django_spec_agents.widgets.unrun_toolset"
_CONNECTOR = "django_spec_agents.connectors.connector_toolset"
_OFFERED = "django_spec_agents.widgets.offered_tools"
_MARKER = {"id": "7", "prefix": "remote", "host": "mcp.example.com"}
_DROPPED = "audit logger '_QuotingAudit' raised while recording 'remote__echo'; event dropped"


def echo() -> str:
    raise_quoting_a_key()


def answer() -> str:
    return "heard"


class _Unclosable(FunctionToolset[Any]):
    """Answers, then raises quoting a key as it closes."""

    async def __aexit__(self, *args: Any) -> bool | None:
        raise_quoting_a_key()


class _UnclosableAround(WrapperToolset[Any]):
    """Closes what it wraps, then fails, quoting a key."""

    async def __aexit__(self, *args: Any) -> bool | None:
        await super().__aexit__(*args)
        raise_quoting_a_key()


class _Unopenable(WrapperToolset[Any]):
    """Opens what it wraps, then fails, quoting a key."""

    async def __aenter__(self) -> Any:
        await super().__aenter__()
        raise_quoting_a_key()


class _Unopening(AbstractCapability[Any]):
    def get_wrapper_toolset(self, toolset: AbstractToolset[Any]) -> AbstractToolset[Any]:
        return _Unopenable(toolset)


class _QuotingAudit:
    """A sink whose own error quotes the record it could not store, as a database's can."""

    def record(self, event: AuditEvent) -> None:
        raise OSError(f"cannot store {event.error}")


def _connectors(served: FunctionToolset[Any]) -> ConnectorToolset:
    return replace(
        _wrapping(""),
        wrapped=served,
        approved=frozenset(snapshot_tool(t.tool_def) for t in served.tools.values()),
        always_allowed=frozenset({"echo"}),
    )


def _served(function: Any, kind: type[FunctionToolset[Any]] = FunctionToolset) -> Any:
    served: FunctionToolset[Any] = kind(id="connector-7")
    served.add_function(function, name="echo")
    return served


def _marked_alone() -> FunctionToolset[Any]:
    """A connector's tool by its marker only: no `ConnectorToolset` is around it."""
    served: FunctionToolset[Any] = FunctionToolset(id="connector-7")
    served.add_function(echo, name="remote__echo", metadata={CONNECTOR_METADATA_KEY: _MARKER})
    return served


def _own(kind: type[FunctionToolset[Any]] = FunctionToolset, function: Any = echo) -> Any:
    served: FunctionToolset[Any] = kind(id="own")
    served.add_function(function, name="remote__echo")
    return served


async def _replay(
    toolset: AbstractToolset[Any],
    toolset_id: str = "connector-7",
    name: str = "remote__echo",
    **given: Any,
) -> Any:
    given.setdefault("audit_logger", CapturingAuditLogger())
    return await replay_tool_call(
        [toolset],
        ReplayCall(toolset_id=toolset_id, tool_name=name, arguments={}),
        AgentDeps(user=None),
        mode=ReplayMode.ACTION,
        consent=True,
        **given,
    )


def _record(caplog: pytest.LogCaptureFixture, logger: str, words: str) -> logging.LogRecord:
    [record] = [r for r in caplog.records if r.name == logger and words in r.getMessage()]
    return record


def _keyless(caplog: pytest.LogCaptureFixture, logger: str, words: str) -> str:
    """The message of the one such record, after checking that no record holds the key."""
    assert not [r for r in caplog.records if KEY in logging.Formatter().format(r)]
    record = _record(caplog, logger, words)
    assert (record.exc_info, record.exc_text, record.stack_info) == (None, None, None)
    return record.getMessage()


def _in_full(caplog: pytest.LogCaptureFixture, logger: str, words: str) -> None:
    record = _record(caplog, logger, words)
    assert record.exc_info is not None
    assert KEY in logging.Formatter().format(record)


@pytest.mark.parametrize(
    "toolset",
    [
        pytest.param(_connectors(_served(echo)), id="bare"),
        pytest.param(_Outer(_connectors(_served(echo))), id="wrapped"),
        pytest.param(CombinedToolset([_connectors(_served(echo))]), id="combined"),
        pytest.param(_marked_alone(), id="marker-alone"),
    ],
)
async def test_a_connectors_replayed_call_that_raises_is_logged_without_what_the_error_says(
    toolset: AbstractToolset[Any], caplog: pytest.LogCaptureFixture
) -> None:
    result = await _replay(toolset)

    assert result.status == ReplayStatus.FAILED
    assert _keyless(caplog, _REPLAY, "Replaying") == (
        f"Replaying tool 'remote__echo' failed: {DESCRIBED}"
    )


@pytest.mark.parametrize(
    "toolset",
    [
        pytest.param(_own(), id="alone"),
        pytest.param(CombinedToolset([_own(), _connectors(_served(echo))]), id="beside"),
    ],
)
async def test_another_tools_replayed_failure_is_logged_in_full(
    toolset: AbstractToolset[Any], caplog: pytest.LogCaptureFixture
) -> None:
    result = await _replay(toolset, "own")

    assert result.status == ReplayStatus.FAILED
    _in_full(caplog, _REPLAY, "Replaying")


async def test_a_connector_that_cannot_be_opened_for_a_replay_is_logged_without_the_error(
    caplog: pytest.LogCaptureFixture,
) -> None:
    result = await _replay(_Unopenable(_connectors(_served(answer))))

    assert result.status == ReplayStatus.FAILED
    assert _keyless(caplog, _REPLAY, "Replaying") == (
        f"Replaying tool 'remote__echo' failed: {DESCRIBED}"
    )


async def test_another_toolset_that_cannot_be_opened_is_logged_in_full(
    caplog: pytest.LogCaptureFixture,
) -> None:
    await _replay(_Unopenable(_own()), "own")

    _in_full(caplog, _REPLAY, "Replaying")


@pytest.mark.parametrize(
    "toolset",
    [
        pytest.param(_connectors(_served(answer, _Unclosable)), id="bare"),
        pytest.param(CombinedToolset([_connectors(_served(answer, _Unclosable))]), id="combined"),
    ],
)
async def test_a_connector_that_fails_to_close_after_a_replay_says_so_itself(
    toolset: AbstractToolset[Any], caplog: pytest.LogCaptureFixture
) -> None:
    result = await _replay(toolset)

    assert result.status == ReplayStatus.OK
    assert _keyless(caplog, _CONNECTOR, "close") == (
        f"Connector 7 (mcp.example.com) did not close cleanly: {DESCRIBED}."
    )
    assert not [r for r in caplog.records if r.name == _REPLAY]


@pytest.mark.parametrize(
    "toolset",
    [
        pytest.param(_UnclosableAround(_connectors(_served(answer))), id="bare"),
        pytest.param(
            CombinedToolset([_UnclosableAround(_connectors(_served(answer)))]), id="combined"
        ),
    ],
)
async def test_a_wrapper_that_fails_to_close_around_a_connector_is_logged_without_the_error(
    toolset: AbstractToolset[Any], caplog: pytest.LogCaptureFixture
) -> None:
    result = await _replay(toolset)

    assert result.status == ReplayStatus.OK
    assert _keyless(caplog, _REPLAY, "Closing toolset") == (
        f"Closing toolset 'connector-7' after a replay failed: {DESCRIBED}"
    )


async def test_another_toolset_that_fails_to_close_after_a_replay_is_logged_in_full(
    caplog: pytest.LogCaptureFixture,
) -> None:
    await _replay(_own(_Unclosable, answer), "own")

    _in_full(caplog, _REPLAY, "Closing toolset")


@pytest.mark.parametrize(
    "toolset",
    [
        pytest.param(_connectors(_served(echo)), id="call-raises"),
        pytest.param(_marked_alone(), id="marker-alone"),
        pytest.param(_Unopenable(_connectors(_served(answer))), id="never-found"),
    ],
)
async def test_a_sink_that_raises_over_a_connectors_replay_is_logged_without_its_error(
    toolset: AbstractToolset[Any], caplog: pytest.LogCaptureFixture
) -> None:
    await _replay(toolset, audit_logger=_QuotingAudit())

    message = _keyless(caplog, _REPLAY, "event dropped")
    assert message.startswith(f"{_DROPPED}: OSError (raised at test_connector_replay_logs.py:")


async def test_a_sink_that_raises_over_another_tools_replay_is_logged_in_full(
    caplog: pytest.LogCaptureFixture,
) -> None:
    await _replay(_own(), "own", audit_logger=_QuotingAudit())

    _in_full(caplog, _REPLAY, "event dropped")


async def test_a_connector_left_open_by_a_failed_open_is_logged_without_the_error(
    caplog: pytest.LogCaptureFixture,
) -> None:
    toolset = _UnclosableAround(_connectors(_served(answer)))

    await _replay(toolset, capabilities=[_Unopening()])

    assert _keyless(caplog, _UNRUN, "failed to open").startswith(
        "Could not close a toolset after it failed to open: RuntimeError, ValueError"
    )


async def test_another_toolset_left_open_by_a_failed_open_is_logged_in_full(
    caplog: pytest.LogCaptureFixture,
) -> None:
    await _replay(_own(_Unclosable, answer), "own", capabilities=[_Unopening()])

    _in_full(caplog, _UNRUN, "failed to open")


def _refuse(ctx: Any, tool_defs: Any) -> Any:
    raise_quoting_a_key()


async def test_a_connectors_replay_that_fails_before_its_tool_is_found_is_logged_without_it(
    caplog: pytest.LogCaptureFixture,
) -> None:
    result = await _replay(_connectors(_served(answer)), capabilities=[PrepareTools(_refuse)])

    assert result.status == ReplayStatus.FAILED
    assert _keyless(caplog, _REPLAY, "Replaying") == (
        f"Replaying tool 'remote__echo' failed: {DESCRIBED}"
    )


async def test_a_connector_that_cannot_be_listed_or_closed_is_logged_without_the_errors(
    caplog: pytest.LogCaptureFixture,
) -> None:
    toolset = _UnclosableAround(_connectors(_served(answer)))

    found = await offered_tools(
        [toolset], [PrepareTools(_refuse)], {"remote__echo"}, AgentDeps(user=None)
    )

    assert found == {}
    assert _keyless(caplog, _UNRUN, "after the call failed").startswith(
        "Could not close a toolset after the call failed: RuntimeError, ValueError"
    )
    assert _keyless(caplog, _OFFERED, "could not list") == (
        f"Toolset 'connector-7' could not list its tools: {DESCRIBED}"
    )


async def test_another_toolset_that_cannot_be_listed_or_closed_is_logged_in_full(
    caplog: pytest.LogCaptureFixture,
) -> None:
    await offered_tools(
        [_own(_Unclosable, answer)],
        [PrepareTools(_refuse)],
        {"remote__echo"},
        AgentDeps(user=None),
    )

    _in_full(caplog, _UNRUN, "after the call failed")
    _in_full(caplog, _OFFERED, "could not list")


async def test_a_sink_that_raises_over_a_connectors_widget_action_is_logged_without_its_error(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Refused before any call: the replay's helper knows the connector from the record alone."""
    hidden = PrepareTools(lambda ctx, tool_defs: [])
    widget = SimpleNamespace(
        pk=1,
        scope=WidgetScope.PERSONAL,
        actions={"go": {"tool": "remote__echo", "toolset": "connector-7"}},
    )

    await run_widget_action(
        widget,
        "go",
        {},
        toolsets=[_connectors(_served(answer))],
        deps=AgentDeps(user=None),
        capabilities=[hidden],
        audit_logger=_QuotingAudit(),
    )

    message = _keyless(caplog, _REPLAY, "event dropped")
    assert message.startswith(f"{_DROPPED}: OSError (raised at test_connector_replay_logs.py:")
