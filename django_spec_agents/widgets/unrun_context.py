from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from pydantic_ai import RunContext
from pydantic_ai.capabilities import AbstractCapability, AgentCapability
from pydantic_ai.messages import ModelMessage, ModelResponse
from pydantic_ai.models import Model, ModelRequestParameters
from pydantic_ai.settings import ModelSettings
from pydantic_ai.toolsets import AbstractToolset
from pydantic_ai.usage import RunUsage

from django_spec_agents.widgets.utils import capabilities_by_key, function_capabilities


def unrun_context(
    toolsets: Iterable[AbstractToolset[Any]],
    deps: Any,
    capabilities: Iterable[AgentCapability[Any]],
    *,
    tool_call_id: str | None = None,
) -> RunContext[Any]:
    """A call's context with no run: all loaded, with the state only a run gives (from 2.83)."""
    given = [one for one in capabilities if isinstance(one, AbstractCapability)]
    known = capabilities_by_key([*given, *function_capabilities(toolsets)])
    ctx = RunContext(
        deps=deps,
        model=_NoModel(),
        usage=RunUsage(),
        tool_call_id=tool_call_id,
        run_step=1,
        capabilities=known,
        loaded_capability_ids={
            one.id or key for key, one in known.items() if one.defer_loading is True
        },
    )
    with_state = getattr(ctx, "with_capability_state", None)
    return ctx if with_state is None else with_state()


class _NoModel(Model):
    """The context's required model, refusing every request: a replay runs no model."""

    @property
    def model_name(self) -> str:
        return "none"

    @property
    def system(self) -> str:
        return "widget-replay"

    async def request(
        self,
        messages: list[ModelMessage],
        model_settings: ModelSettings | None,
        model_request_parameters: ModelRequestParameters,
    ) -> ModelResponse:
        raise RuntimeError("A replayed tool call has no model to ask.")


__all__ = ["unrun_context"]
