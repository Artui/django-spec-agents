from __future__ import annotations

import logging
from collections.abc import Iterable
from copy import copy
from dataclasses import fields, replace
from typing import Any

from django.core.exceptions import PermissionDenied
from pydantic_ai.capabilities import AbstractCapability, DynamicCapability
from pydantic_ai.tools import ToolDefinition
from pydantic_ai.toolsets import AbstractToolset, CombinedToolset, WrapperToolset

from django_spec_agents.policy.failure.describe_failure import describe_failure

# django-spec-mcp's JSON-RPC `FORBIDDEN`; its own enum sits behind the `[mcp]` extra.
_FORBIDDEN = -32006


def function_capabilities(
    toolsets: Iterable[AbstractToolset[Any]],
) -> list[DynamicCapability[Any]]:
    """The capabilities given as functions that bring one of these toolsets."""
    leaves: list[AbstractToolset[Any]] = []
    for toolset in toolsets:
        toolset.apply(leaves.append)
    owners = [getattr(getattr(leaf, "toolset_func", None), "__self__", None) for leaf in leaves]
    return [owner for owner in owners if isinstance(owner, DynamicCapability)]


def is_in_a_connector(toolsets: Iterable[AbstractToolset[Any]], toolset_id: str | None) -> bool:
    """By `connector_id`, read by name: importing `connectors` needs the app registry."""
    return any(_under_a_connector(toolset, toolset_id) for toolset in toolsets)


def _under_a_connector(toolset: AbstractToolset[Any], toolset_id: str | None) -> bool:
    if getattr(toolset, "connector_id", None) is not None:
        leaves: list[AbstractToolset[Any]] = []
        toolset.apply(leaves.append)
        return any(leaf.id == toolset_id for leaf in leaves)
    if isinstance(toolset, WrapperToolset):
        return _under_a_connector(toolset.wrapped, toolset_id)
    if isinstance(toolset, CombinedToolset):
        return is_in_a_connector(toolset.toolsets, toolset_id)
    return False


def warn_of_failure(
    logger: logging.Logger,
    error: BaseException,
    message: str,
    *args: object,
    from_connector: bool,
) -> None:
    """With the traceback, but not a connector's, whose message can quote a URL with a key."""
    if from_connector:
        logger.warning(message + ": %s", *args, describe_failure(error), stacklevel=2)
    else:
        logger.warning(message, *args, exc_info=error, stacklevel=2)


def capabilities_by_key(
    capabilities: Iterable[AbstractCapability[Any]],
) -> dict[str, AbstractCapability[Any]]:
    """Each with those inside it, once: by its id, or a made-up key where it has none of its own."""
    found: list[AbstractCapability[Any]] = []
    for capability in capabilities:
        capability.apply(found.append)
    known: dict[str, AbstractCapability[Any]] = {}
    for capability in found:
        if any(capability is one for one in known.values()):
            continue
        key = capability.id
        if key is None or key in known:
            key = f"<unrun:{len(known)}>"
        known[key] = capability
    return known


def own_copy(tool_def: ToolDefinition) -> ToolDefinition:
    """A definition whose every field is its own, so a hook's edit in place stays in it."""
    own = {
        field.name: copy(_containers(getattr(tool_def, field.name))) for field in fields(tool_def)
    }
    return replace(tool_def, **own)


def _containers(value: Any) -> Any:
    """The containers of a value, copied; any other object in them, a lock say, is left alone."""
    if isinstance(value, dict):
        return {key: _containers(item) for key, item in value.items()}
    if isinstance(value, set):
        return set(value)
    if isinstance(value, list):
        return [_containers(item) for item in value]
    if type(value) is tuple:
        return tuple(_containers(item) for item in value)
    return value


def is_denial(error: BaseException) -> bool:
    """Whether `error` says this user may not make the call, raised here or by an MCP server."""
    return isinstance(error, _denial_types()) or _forbidden_by_a_server(error)


def _denial_types() -> tuple[type[BaseException], ...]:
    """Django's refusal, and the kernel's two where `[specs]` or `[mcp]` installs it."""
    try:
        from django_service_specs import NotPermitted, PrincipalUnavailable  # noqa: PLC0415 - the [specs] extra
    except ImportError:
        return (PermissionDenied,)
    return (PermissionDenied, NotPermitted, PrincipalUnavailable)


def _forbidden_by_a_server(error: BaseException) -> bool:
    """Whether a JSON-RPC `FORBIDDEN` sits in the cause chain, where the MCP client leaves it."""
    current: BaseException | None = error
    while current is not None:
        payload: Any = getattr(current, "error", None)
        if getattr(payload, "code", None) == _FORBIDDEN:
            return True
        current = current.__cause__
    return False
