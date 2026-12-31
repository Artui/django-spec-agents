from __future__ import annotations

import logging
from typing import Any

import pytest

from django_spec_agents.policy.audit.logging_audit_logger import LoggingAuditLogger
from django_spec_agents.policy.audit.types.audit_event import AuditEvent
from django_spec_agents.widgets.types.replay_status import ReplayStatus


def _event(**fields: Any) -> AuditEvent:
    defaults: dict[str, Any] = {
        "tool_name": "ping",
        "arguments_repr": "{}",
        "duration_ms": 1.0,
        "success": True,
    }
    return AuditEvent(**{**defaults, **fields})


def test_success_logs_at_info(caplog) -> None:  # noqa: ANN001
    logger = LoggingAuditLogger("test_logger.success")
    caplog.set_level(logging.INFO, logger="test_logger.success")
    logger.record(_event(arguments_repr='{"a": 1}', duration_ms=12.34, result_size=100))
    assert any(r.levelno == logging.INFO and "tool=ping" in r.message for r in caplog.records)


def test_failure_logs_at_warning(caplog) -> None:  # noqa: ANN001
    logger = LoggingAuditLogger("test_logger.failure")
    caplog.set_level(logging.WARNING, logger="test_logger.failure")
    logger.record(_event(tool_name="boom", success=False, error="ValueError: kaboom"))
    warning = next(r for r in caplog.records if r.levelno == logging.WARNING)
    assert "boom" in warning.message
    assert "ValueError" in warning.message


def test_context_fields_ride_the_log_line_when_set(caplog) -> None:  # noqa: ANN001
    logger = LoggingAuditLogger("test_logger.context")
    caplog.set_level(logging.INFO, logger="test_logger.context")
    logger.record(
        _event(
            result_size=2,
            organization_id="acme",
            target_type="order",
            target_id="42",
            ip_address="10.0.0.7",
            answered_by="routine:7",
            connector_id="3",
            connector_host="mcp.example.com",
        )
    )
    message = caplog.records[0].message
    assert "connector=3 connector_host=mcp.example.com" in message
    assert "org=acme" in message
    assert "target=order:42" in message
    assert "ip=10.0.0.7" in message
    assert "answered_by=routine:7" in message


def test_partial_target_renders_with_placeholder(caplog) -> None:  # noqa: ANN001
    logger = LoggingAuditLogger("test_logger.partial")
    caplog.set_level(logging.INFO, logger="test_logger.partial")
    logger.record(_event(target_id="42"))
    assert "target=?:42" in caplog.records[0].message


def test_a_call_a_view_started_says_so_on_the_log_line(caplog) -> None:  # noqa: ANN001
    logger = LoggingAuditLogger("test_logger.view")
    caplog.set_level(logging.INFO, logger="test_logger.view")
    logger.record(_event(connector_id="3", started_by="view"))
    logger.record(_event(connector_id="3"))
    first, second = (record.message for record in caplog.records)
    assert first.endswith("connector=3 started_by=view")
    assert "started_by" not in second


def test_a_named_agents_call_names_the_whole_chain_on_the_log_line(caplog) -> None:  # noqa: ANN001
    logger = LoggingAuditLogger("test_logger.chain")
    caplog.set_level(logging.INFO, logger="test_logger.chain")
    logger.record(_event(chain=(("agent", "triage"), ("user", "7"))))
    logger.record(_event())
    first, second = (record.message for record in caplog.records)
    assert first.endswith(" chain=agent:triage,user:7")
    assert "chain" not in second


def test_an_impersonated_call_names_the_subject_on_the_log_line_and_no_other_does(caplog) -> None:  # noqa: ANN001
    logger = LoggingAuditLogger("test_logger.impersonated")
    caplog.set_level(logging.INFO, logger="test_logger.impersonated")
    logger.record(_event(impersonated=("user", "42")))
    logger.record(_event(success=False, error="E: no", impersonated=("user", "42")))
    logger.record(_event())
    done, failed, plain = (record.message for record in caplog.records)
    assert done == "tool=ping duration_ms=1.00 result_size=None args={} impersonated=user:42"
    assert failed == "tool=ping duration_ms=1.00 error=E: no args={} impersonated=user:42"
    assert plain == "tool=ping duration_ms=1.00 result_size=None args={}"


def test_the_user_and_how_the_call_was_cleared_ride_the_log_line_when_set(caplog) -> None:  # noqa: ANN001
    logger = LoggingAuditLogger("test_logger.cleared")
    caplog.set_level(logging.INFO, logger="test_logger.cleared")
    logger.record(_event(user_id="7", clearance="approved", answered_by="routine:3"))
    logger.record(_event(success=False, error="E: no", user_id="7"))
    done, failed = (record.message for record in caplog.records)
    assert done.endswith(" args={} user=7 clearance=approved answered_by=routine:3")
    assert failed.endswith(" error=E: no args={} user=7")


@pytest.mark.parametrize(
    ("error", "logged"),
    [
        pytest.param("HTTPStatusError: 401 for https://x/?key=s3cret", "HTTPStatusError", id="run"),
        pytest.param("ToolFailedError: no: s3cret, really", "ToolFailedError", id="colons"),
        pytest.param("ToolFailedError: two\nlines: s3cret", "ToolFailedError", id="lines"),
        pytest.param("CancelledError: ", "CancelledError", id="no-message"),
        pytest.param(
            "RuntimeError, ConnectError (raised at client.py:41)",
            "RuntimeError, ConnectError",
            id="view",
        ),
        pytest.param("failed: RuntimeError: s3cret", "failed: RuntimeError", id="replay"),
        pytest.param("unavailable: s3cret is gone", "unavailable", id="replay-status-only"),
        pytest.param("s3cret is no class name", "withheld", id="unnamed"),
        pytest.param("s3cret", "withheld", id="one-word"),
        pytest.param("the key s3cret: denied", "withheld", id="unnamed-with-a-colon"),
        pytest.param(None, "None", id="is-error-result"),
    ],
)
def test_a_connectors_failure_is_logged_by_class_name_alone(
    error: str | None, logged: str, caplog: pytest.LogCaptureFixture
) -> None:
    logger = LoggingAuditLogger("test_logger.connector")
    logger.record(_event(success=False, error=error, connector_id="4"))
    assert caplog.messages == [f"tool=ping duration_ms=1.00 error={logged} args={{}} connector=4"]


@pytest.mark.parametrize("status", [s for s in ReplayStatus if s != ReplayStatus.OK])
def test_every_status_a_failed_replay_is_recorded_with_is_kept_beside_the_class_name(
    status: ReplayStatus, caplog: pytest.LogCaptureFixture
) -> None:
    logger = LoggingAuditLogger("test_logger.replay")
    logger.record(_event(success=False, error=f"{status}: McpError: s3cret", connector_id="4"))
    assert f"error={status}: McpError args=" in caplog.messages[0]


def test_another_tools_failure_is_logged_with_its_message(
    caplog: pytest.LogCaptureFixture,
) -> None:
    LoggingAuditLogger("test_logger.own").record(_event(success=False, error="ValueError: a: b"))
    assert caplog.messages == ["tool=ping duration_ms=1.00 error=ValueError: a: b args={}"]
