from __future__ import annotations

from typing import Any

import httpx2
import pytest

from django_spec_agents.connectors import ConnectorUrlRefusedError, connector_http_client
from tests.connectors.testapp.models import FakeDnsPolicy

PUBLIC = "93.184.216.34"


def _client(seen: list[httpx2.Request], status: int = 302) -> httpx2.AsyncClient:
    def answer(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        return httpx2.Response(status, headers={"location": "https://127.0.0.1/"})

    return connector_http_client(FakeDnsPolicy(), lambda: httpx2.MockTransport(answer))


class _RetryOn401(httpx2.Auth):
    """Sends the same request again after a 401, as OAuth and digest auth do."""

    def auth_flow(self, request: httpx2.Request) -> Any:
        response = yield request
        if response.status_code == 401:
            request.headers["authorization"] = "Bearer fresh"
            yield request


async def test_a_request_goes_to_the_checked_address_under_its_own_name() -> None:
    seen: list[httpx2.Request] = []

    response = await _client(seen).get("https://mcp.example.com:8443/mcp/")

    [sent] = seen
    assert (sent.url.host, sent.url.port, sent.url.path) == (PUBLIC, 8443, "/mcp/")
    assert sent.headers["host"] == "mcp.example.com:8443"
    assert sent.extensions["sni_hostname"] == "mcp.example.com"
    assert response.status_code == 302, "a redirect is answered, never followed"
    assert response.request.url.host == "mcp.example.com", "a relative redirect joins the name"


async def test_a_resent_request_is_checked_again_under_its_own_name() -> None:
    seen: list[httpx2.Request] = []

    await _client(seen, status=401).get("https://mcp.example.com/mcp/", auth=_RetryOn401())

    assert [(r.url.host, r.extensions["sni_hostname"]) for r in seen] == [
        (PUBLIC, "mcp.example.com"),
        (PUBLIC, "mcp.example.com"),
    ]
    assert seen[1].headers["authorization"] == "Bearer fresh"


async def test_each_name_gets_its_own_transport_though_they_share_an_address(
    dns: dict[str, list[str]],
) -> None:
    dns["auth.example.com"] = [PUBLIC]
    made: list[httpx2.MockTransport] = []

    def factory() -> httpx2.MockTransport:
        made.append(httpx2.MockTransport(lambda request: httpx2.Response(200)))
        return made[-1]

    client = connector_http_client(FakeDnsPolicy(), factory)
    await client.get("https://mcp.example.com/mcp/")
    await client.get("https://mcp.example.com/mcp/")
    await client.get("https://auth.example.com/token")

    assert len(made) == 2


async def test_an_ipv6_address_is_pinned_in_brackets(dns: dict[str, list[str]]) -> None:
    dns["mcp.example.com"] = ["2606:4700::1111"]
    seen: list[httpx2.Request] = []

    await _client(seen).get("https://mcp.example.com/mcp/")

    assert str(seen[0].url) == "https://[2606:4700::1111]/mcp/"


@pytest.mark.parametrize(
    ("addresses", "url"),
    [
        (["127.0.0.1"], "https://mcp.example.com/"),
        ([PUBLIC, "10.0.0.7"], "https://mcp.example.com/"),
        ([PUBLIC], "http://mcp.example.com/"),
        ([PUBLIC], "https://user:secret@mcp.example.com/"),
    ],
    ids=["loopback", "one-private-among-public", "plain-http", "userinfo"],
)
async def test_a_refused_request_is_never_sent(
    dns: dict[str, list[str]], addresses: list[str], url: str
) -> None:
    dns["mcp.example.com"] = addresses
    seen: list[httpx2.Request] = []

    with pytest.raises(ConnectorUrlRefusedError):
        await _client(seen).get(url)

    assert seen == []


async def test_closing_the_client_closes_the_transport_it_guards() -> None:
    closed: list[bool] = []

    class _Closing(httpx2.MockTransport):
        async def aclose(self) -> None:
            closed.append(True)

    client = connector_http_client(
        FakeDnsPolicy(), lambda: _Closing(lambda r: httpx2.Response(200))
    )
    await client.get("https://mcp.example.com/")
    await client.get("https://93.184.216.34/")
    await client.aclose()

    assert closed == [True, True]


def test_the_default_transport_is_a_plain_one_ignoring_the_environment() -> None:
    client = connector_http_client(FakeDnsPolicy())

    assert isinstance(client._transport._transport_factory(), httpx2.AsyncHTTPTransport)
    assert client.trust_env is False
    assert client.follow_redirects is False
