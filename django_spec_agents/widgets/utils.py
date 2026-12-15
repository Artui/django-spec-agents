from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from django.core.exceptions import PermissionDenied
from pydantic_ai.capabilities import AbstractCapability, DynamicCapability
from pydantic_ai.toolsets import AbstractToolset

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


def is_denial(error: BaseException) -> bool:
    """Whether `error` says this user may not make the call, raised here or by an MCP server."""
    return isinstance(error, _denial_types()) or _forbidden_by_a_server(error)


def _denial_types() -> tuple[type[BaseException], ...]:
    """Django's refusal, and the kernel's two where `[specs]` or `[mcp]` installs it."""
    try:
        from django_service_specs import NotPermitted, PrincipalUnavailable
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
