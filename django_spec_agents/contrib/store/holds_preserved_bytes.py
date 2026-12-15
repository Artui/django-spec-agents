from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from django_spec_agents.contrib.store.types.preserved_file_activity_type import (
    PRESERVED_FILE_ACTIVITY_TYPE,
)

_BASE64_MARKER = ";base64,"


def holds_preserved_bytes(message: Any) -> bool:
    """True for a ``pydantic_ai_file`` activity whose URL is a base64 data URL with a payload."""
    if (
        not isinstance(message, Mapping)
        or message.get("activityType") != PRESERVED_FILE_ACTIVITY_TYPE
    ):
        return False
    content = message.get("content")
    url = content.get("url") if isinstance(content, Mapping) else None
    return (
        isinstance(url, str) and url.startswith("data:") and bool(url.partition(_BASE64_MARKER)[2])
    )


__all__ = ["holds_preserved_bytes"]
