from __future__ import annotations

# --8<-- [start:recipe]
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from pydantic_ai import RunContext, ToolFailed
from pydantic_ai.capabilities import AbstractCapability, WrapToolExecuteHandler
from pydantic_ai.exceptions import ToolFailedError
from pydantic_ai.messages import ToolCallPart
from pydantic_ai.tools import ToolDefinition

from django_spec_agents.connectors import ConnectorLimitError

WORDS = {
    "call_timeout": "We stopped waiting for this service.",
    "max_result_bytes": "This service sent more than we accept.",
}


@dataclass
class WordConnectorLimits(AbstractCapability[Any]):
    say: Callable[[str, str], None]

    async def wrap_tool_execute(
        self,
        ctx: RunContext[Any],
        *,
        call: ToolCallPart,
        tool_def: ToolDefinition,
        args: dict[str, Any],
        handler: WrapToolExecuteHandler,
    ) -> Any:
        try:
            return await handler(args)
        except (ToolFailedError, ToolFailed) as error:
            failed = error.__cause__ if isinstance(error, ToolFailedError) else error
            if isinstance(failed, ConnectorLimitError):
                self.say(call.tool_call_id, WORDS[failed.limit])
            raise


# --8<-- [end:recipe]
