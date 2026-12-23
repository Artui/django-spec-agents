from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from django.core.exceptions import PermissionDenied
from django_spec_mcp import JsonRpcError, JsonRpcErrorCode


def tool_pages(server: Any, *, user: Any, request: Any = None) -> Iterator[dict[str, Any]]:
    """Each page of the server's listing for ``user``, the tools unavailable now included."""
    cursor: str | None = None
    while True:
        page = server.list_tools(cursor, user=user, request=request, include_unavailable=True)
        if isinstance(page, JsonRpcError):
            if page.code == JsonRpcErrorCode.FORBIDDEN:
                raise PermissionDenied(f"MCP tools/list refused: {page.message}")
            raise RuntimeError(f"MCP tools/list failed: {page.message}")
        yield page
        cursor = page.get("nextCursor")
        if cursor is None:
            return
