from __future__ import annotations

from enum import StrEnum


class CallClearance(StrEnum):
    """What let a tool call run, as `AuditEvent.clearance` records it."""

    APPROVED = "approved"
    """The call was approved: by a person when the event's ``answered_by`` is ``None``, else by
    what ``answered_by`` names, in the person's place."""

    ALWAYS_ALLOWED = "always_allowed"
    """A connector's tool ran unasked, because the person had chosen to always allow it."""

    NOT_NEEDED = "not_needed"
    """The tool asks nobody."""


__all__ = ["CallClearance"]
