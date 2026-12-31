from __future__ import annotations

import logging
import re

from django_spec_agents.policy.audit.types.audit_event import AuditEvent

# The class names `error` opens with, after a replay's status: `ClassName: message` from a run or
# a replay, `ClassName, CauseName (raised at file:line)` from a view.
_NAMES = re.compile(
    r"(?:(?:refused|unavailable|failed|client): )?\w+(?:, \w+)*(?=: | \(raised at )"
)


class LoggingAuditLogger:
    """Writes audit events to the Python ``logging`` framework.

    Successful invocations log at ``INFO``; failures log at ``WARNING``
    with the error message included. A connector's failed call logs only the
    error's class names: its message can quote a URL that holds a key.
    """

    def __init__(self, logger_name: str = "django_pydantic_agent.audit") -> None:
        self._logger = logging.getLogger(logger_name)

    def record(self, event: AuditEvent) -> None:
        if event.success:
            self._logger.info(
                "tool=%s duration_ms=%.2f result_size=%s args=%s%s",
                event.tool_name,
                event.duration_ms,
                event.result_size,
                event.arguments_repr,
                _context_suffix(event),
            )
        else:
            self._logger.warning(
                "tool=%s duration_ms=%.2f error=%s args=%s%s",
                event.tool_name,
                event.duration_ms,
                _error(event),
                event.arguments_repr,
                _context_suffix(event),
            )


def _error(event: AuditEvent) -> str | None:
    if event.connector_id is None or event.error is None:
        return event.error
    named = _NAMES.match(event.error)
    return "withheld" if named is None else named.group()


def _context_suffix(event: AuditEvent) -> str:
    """The optional multi-tenant / request-context fields, when set."""
    parts = [
        f" {label}={value}"
        for label, value in (
            ("org", event.organization_id),
            ("target", _target(event)),
            ("ip", event.ip_address),
            ("user", event.user_id),
            ("clearance", event.clearance),
            ("answered_by", event.answered_by),
            ("connector", event.connector_id),
            ("connector_host", event.connector_host),
            ("started_by", event.started_by),
            ("chain", _chain(event)),
            ("impersonated", _impersonated(event)),
        )
        if value is not None
    ]
    return "".join(parts)


def _chain(event: AuditEvent) -> str | None:
    if event.chain is None:
        return None
    return ",".join(f"{kind}:{identifier}" for kind, identifier in event.chain)


def _impersonated(event: AuditEvent) -> str | None:
    return None if event.impersonated is None else ":".join(event.impersonated)


def _target(event: AuditEvent) -> str | None:
    if event.target_type is None and event.target_id is None:
        return None
    return f"{event.target_type or '?'}:{event.target_id or '?'}"


__all__ = ["LoggingAuditLogger"]
