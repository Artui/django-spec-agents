from __future__ import annotations

from typing import Any, Literal

from pydantic_ai import ToolFailed


class ConnectorLimitError(ToolFailed):
    """A model's connector call ended on a limit of this host's, which replaces the server's words.

    `limit` names the `ConnectorLimits` field the call went past. In a run, pydantic-ai raises
    its own `ToolFailedError` from this one, so a capability's `wrap_tool_execute` reads it as
    that error's `__cause__`. The tool return and the audit record keep only the message.
    """

    def __init__(self, message: str, limit: Literal["call_timeout", "max_result_bytes"]) -> None:
        super().__init__(message)
        self.limit = limit

    def __reduce__(self) -> tuple[Any, ...]:
        """An exception is rebuilt from `args` alone, which lack `limit`."""
        return type(self), (self.message, self.limit)


__all__ = ["ConnectorLimitError"]
