from __future__ import annotations

import json
from typing import Any

import httpx2
import pytest
from django.core.handlers.asgi import ASGIHandler

from django_spec_agents.connectors import connector_view_toolset
from django_spec_agents.connectors.connector_http_client import connector_http_client
from tests.connectors.test_connector_toolset import _Store
from tests.connectors.test_connector_views import VIEW, _connector, server_module
from tests.connectors.test_connector_views import wire as wire  # noqa: F401


class _Counting(httpx2.ASGITransport):
    """Records each request's method and session; `legacy` refuses `server/discover`."""

    def __init__(self, sent: list[tuple[str, str | None]], *, legacy: bool) -> None:
        super().__init__(app=ASGIHandler())
        self.sent, self.legacy = sent, legacy

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        self.sent.append((request.method, request.headers.get("mcp-session-id")))
        if self.legacy and request.headers.get("mcp-method") == "server/discover":
            error = {"code": -32601, "message": "Method not found"}
            reply = {
                "jsonrpc": "2.0",
                "id": json.loads(await request.aread())["id"],
                "error": error,
            }
            return httpx2.Response(200, json=reply)
        return await super().handle_async_request(request)


async def _load(monkeypatch: pytest.MonkeyPatch, *, legacy: bool) -> list[tuple[str, str | None]]:
    sent: list[tuple[str, str | None]] = []
    connector = await _connector()
    transport = _Counting(sent, legacy=legacy)

    def client(url_policy: Any) -> httpx2.AsyncClient:
        return connector_http_client(url_policy, lambda: transport)

    monkeypatch.setattr(server_module, "connector_http_client", client)
    toolset = await connector_view_toolset(connector, _Store(), None)
    async with toolset:
        await toolset.read_view(VIEW)
    return sent


@pytest.mark.django_db(transaction=True)
async def test_a_view_load_on_a_handshake_server_ends_its_session_with_one_delete(
    wire: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent = await _load(monkeypatch, legacy=True)

    sessions = {session for _, session in sent if session}
    assert len(sessions) == 1
    assert [(m, s) for m, s in sent if m == "DELETE"] == [("DELETE", sessions.pop())]
    assert sent[-1][0] == "DELETE"


@pytest.mark.django_db(transaction=True)
async def test_a_view_load_on_a_discover_server_holds_no_session_to_end(
    wire: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent = await _load(monkeypatch, legacy=False)

    assert sent
    assert all(method == "POST" and session is None for method, session in sent)
