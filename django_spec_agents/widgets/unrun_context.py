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

from django_spec_agents.widgets.utils import function_capabilities


def unrun_context(
    toolsets: Iterable[AbstractToolset[Any]],
    deps: Any,
    capabilities: Iterable[AgentCapability[Any]],
    *,
    tool_call_id: str | None = None,
) -> RunContext[Any]:
    """The context of a call no run makes, naming `capabilities` as a run's context would."""
    found: list[AbstractCapability[Any]] = []
    for capability in capabilities:
        if isinstance(capability, AbstractCapability):
            capability.apply(found.append)
    found.extend(function_capabilities(toolsets))
    return RunContext(
        deps=deps,
        model=_NoModel(),
        usage=RunUsage(),
        tool_call_id=tool_call_id,
        run_step=1,
        capabilities=_by_key(found),
    )


def _by_key(found: list[AbstractCapability[Any]]) -> dict[str, AbstractCapability[Any]]:
    """Each once, under its id, or under a made-up key where it has none or another took it."""
    known: dict[str, AbstractCapability[Any]] = {}
    for capability in found:
        if any(capability is one for one in known.values()):
            continue
        key = capability.id
        if key is None or key in known:
            key = f"<unrun:{len(known)}>"
        known[key] = capability
    return known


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
