from __future__ import annotations

from typing import Any

from django.core.exceptions import PermissionDenied

# django-spec-mcp's JSON-RPC `FORBIDDEN`; its own enum sits behind the `[mcp]` extra.
_FORBIDDEN = -32006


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
