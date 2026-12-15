from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from django_spec_agents.contrib.store.types.enqueued_messages_activity_type import (
    ENQUEUED_MESSAGES_ACTIVITY_TYPE,
)


def enqueued_deliveries(message: Any) -> list[Any] | None:
    """The messages an enqueued-messages activity delivers, or None for any other message."""
    if (
        isinstance(message, Mapping)
        and message.get("activityType") == ENQUEUED_MESSAGES_ACTIVITY_TYPE
        and isinstance(message.get("content"), Mapping)
        and isinstance(message["content"].get("messages"), list)
    ):
        return message["content"]["messages"]
    return None


__all__ = ["enqueued_deliveries"]
