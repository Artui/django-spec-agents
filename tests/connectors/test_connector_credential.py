from __future__ import annotations

import importlib
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx2
import pytest
from asgiref.sync import sync_to_async

from django_spec_agents.connectors import (
    ConnectorUrlRefusedError,
    CredentialHolder,
    TokenPair,
    connector_credential,
)
from django_spec_agents.connectors.connector_http_client import connector_http_client
from django_spec_agents.connectors.types.credential import Credential
from tests.connectors.conftest import PUBLIC
from tests.connectors.testapp.models import TenantConnector

URL = "https://mcp.example.com/mcp/"
TOKEN_URL = "https://mcp.example.com/token"
credential_module = importlib.import_module("django_spec_agents.connectors.connector_credential")


@dataclass(kw_only=True)
class _OAuthPair(TokenPair):
    token_endpoint: str
    client_id: str
    client_secret: str | None = None

    async def refresh(self, client: httpx2.AsyncClient) -> TokenPair:
        answer = await client.post(
            self.token_endpoint,
            data={"grant_type": "refresh_token", "refresh_token": self.refresh_token or ""},
        )
        answer.raise_for_status()
        body = answer.json()
        return _OAuthPair(
            access_token=body["access_token"],
            refresh_token=body["refresh_token"],
            expires_at=datetime.now(UTC) + timedelta(seconds=body["expires_in"]),
            token_endpoint=self.token_endpoint,
            client_id=self.client_id,
        )


@dataclass(kw_only=True)
class _SelfRefreshingPair(TokenPair):
    async def refresh(self, client: httpx2.AsyncClient) -> TokenPair:
        self.access_token = "fresh"
        self.refresh_token = "rotated"
        self.expires_at = datetime.now(UTC) + timedelta(hours=1)
        return self


class _Store:
    def __init__(self, *held: Credential | None) -> None:
        self.held = list(held)
        self.asked: list[Any] = []
        self.saved: list[tuple[Any, Credential]] = []

    async def get(self, connector: Any, user: Any) -> Credential | None:
        self.asked.append(user)
        return self.held.pop(0) if len(self.held) > 1 else self.held[0]

    async def save(self, connector: Any, user: Any, credential: Credential) -> None:
        self.saved.append((user, credential))

    async def revoke(self, connector: Any, user: Any) -> None: ...

    async def revoke_all(self, connector: Any) -> None: ...


class _TokenEndpoint:
    def __init__(self, status: int = 200) -> None:
        self.status = status
        self.requests: list[httpx2.Request] = []
        self.clients: list[httpx2.AsyncClient] = []
        self.meanwhile: Callable[[], None] = lambda: None

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        self.meanwhile()
        body = {"access_token": "fresh", "refresh_token": "rotated", "expires_in": 3600}
        return httpx2.Response(self.status, json=body)


@pytest.fixture
def endpoint(monkeypatch: pytest.MonkeyPatch) -> _TokenEndpoint:
    endpoint = _TokenEndpoint()

    def client(url_policy: Any) -> httpx2.AsyncClient:
        built = connector_http_client(url_policy, lambda: httpx2.MockTransport(endpoint))
        endpoint.clients.append(built)
        return built

    monkeypatch.setattr(credential_module, "connector_http_client", client)
    return endpoint


def _pair(expires_in: float | None, *, refresh_token: str | None = "old-refresh") -> _OAuthPair:
    expires_at = None if expires_in is None else datetime.now(UTC) + timedelta(seconds=expires_in)
    return _OAuthPair(
        access_token="stale",
        refresh_token=refresh_token,
        expires_at=expires_at,
        token_endpoint=TOKEN_URL,
        client_id="client",
    )


def _connector(**fields: Any) -> TenantConnector:
    return TenantConnector.objects.create(name="remote", url=URL, **fields)


@pytest.mark.parametrize("held", [None, "a-token", httpx2.BasicAuth("u", "p")])
@pytest.mark.django_db(transaction=True)
async def test_a_plain_credential_comes_back_as_the_store_gave_it(
    endpoint: _TokenEndpoint, member: Any, held: Credential | None
) -> None:
    connector = await sync_to_async(_connector)()
    store = _Store(held)
    assert await connector_credential(connector, store, member) is held
    assert store.asked == [member]
    assert (store.saved, endpoint.requests) == ([], [])


@pytest.mark.parametrize(
    ("pair", "why"),
    [
        (_pair(3600), "an hour left"),
        (_pair(None), "no expiry"),
        (_pair(-60, refresh_token=None), "no refresh token"),
    ],
)
@pytest.mark.django_db(transaction=True)
async def test_a_pair_it_need_not_refresh_connects_with_its_access_token(
    endpoint: _TokenEndpoint, member: Any, pair: _OAuthPair, why: str
) -> None:
    connector = await sync_to_async(_connector)()
    store = _Store(pair)
    assert await connector_credential(connector, store, member) == "stale", why
    assert (store.saved, endpoint.requests) == ([], [])


@pytest.mark.parametrize("expires_in", [-60, 30], ids=["expired", "within-leeway"])
@pytest.mark.django_db(transaction=True)
async def test_a_due_pair_is_refreshed_through_the_guarded_client_and_saved_back(
    endpoint: _TokenEndpoint, member: Any, expires_in: float
) -> None:
    connector = await sync_to_async(_connector)()
    store = _Store(_pair(expires_in))
    assert await connector_credential(connector, store, member) == "fresh"
    [request] = endpoint.requests
    assert str(request.url) == f"https://{PUBLIC}/token"
    assert request.headers["host"] == "mcp.example.com"
    assert b"refresh_token=old-refresh" in request.content
    [(user, saved)] = store.saved
    assert user is member
    assert isinstance(saved, _OAuthPair)
    assert (saved.access_token, saved.refresh_token) == ("fresh", "rotated")
    assert [client.is_closed for client in endpoint.clients] == [True]


@pytest.mark.django_db(transaction=True)
async def test_a_shared_connectors_refreshed_pair_is_saved_under_no_user(
    endpoint: _TokenEndpoint, member: Any
) -> None:
    connector = await sync_to_async(_connector)(shared_credential=True)
    store = _Store(_pair(-60))
    assert await connector_credential(connector, store, member) == "fresh"
    assert store.asked == [None, None]
    assert [user for user, _ in store.saved] == [None]


@pytest.mark.django_db(transaction=True)
async def test_a_credential_revoked_while_it_refreshes_is_not_saved_again(
    endpoint: _TokenEndpoint, member: Any
) -> None:
    connector = await sync_to_async(_connector)()
    store = _Store(_pair(-60))
    endpoint.meanwhile = lambda: store.held.__setitem__(0, None)
    assert await connector_credential(connector, store, member) is None
    assert len(endpoint.requests) == 1
    assert store.saved == []


@pytest.mark.parametrize(
    ("changed", "used"),
    [
        ({"access_token": "signed-in"}, "signed-in"),
        ({"refresh_token": "signed-in-refresh"}, "stale"),
        (None, "pasted"),
    ],
    ids=["access-token", "refresh-token", "plain"],
)
@pytest.mark.django_db(transaction=True)
async def test_a_credential_replaced_while_it_refreshes_is_kept_and_used(
    endpoint: _TokenEndpoint, member: Any, changed: dict[str, str] | None, used: str
) -> None:
    connector = await sync_to_async(_connector)()
    pair = _pair(-60)
    store = _Store(pair)
    current = "pasted" if changed is None else replace(pair, **changed)
    endpoint.meanwhile = lambda: store.held.__setitem__(0, current)
    assert await connector_credential(connector, store, member) == used
    assert len(endpoint.requests) == 1
    assert store.saved == []


@pytest.mark.django_db(transaction=True)
async def test_a_pair_that_refreshes_itself_in_place_is_still_saved(member: Any) -> None:
    connector = await sync_to_async(_connector)()
    due = datetime.now(UTC) - timedelta(seconds=60)
    first, again = (
        _SelfRefreshingPair(access_token="stale", refresh_token="old-refresh", expires_at=due)
        for _ in range(2)
    )
    store = _Store(first, again)
    assert await connector_credential(connector, store, member) == "fresh"
    assert store.saved == [(member, first)]


@pytest.mark.django_db(transaction=True)
async def test_a_refresh_to_a_refused_address_never_leaves(member: Any) -> None:
    connector = await sync_to_async(_connector)()
    pair = _pair(-60)
    pair.token_endpoint = "https://10.0.0.1/token"
    store = _Store(pair)
    with pytest.raises(ConnectorUrlRefusedError):
        await connector_credential(connector, store, member)
    assert store.saved == []


@pytest.mark.django_db(transaction=True)
async def test_a_failed_refresh_takes_the_pair_another_run_saved(
    endpoint: _TokenEndpoint, member: Any
) -> None:
    endpoint.status = 400
    connector = await sync_to_async(_connector)()
    winner = _pair(3600)
    winner.access_token = "winner"
    store = _Store(_pair(-60), winner)
    assert await connector_credential(connector, store, member) == "winner"
    assert store.saved == []


@pytest.mark.django_db(transaction=True)
async def test_a_failed_refresh_takes_a_plain_credential_another_run_saved(
    endpoint: _TokenEndpoint, member: Any
) -> None:
    endpoint.status = 400
    connector = await sync_to_async(_connector)()
    store = _Store(_pair(-60), "pasted")
    assert await connector_credential(connector, store, member) == "pasted"


@pytest.mark.django_db(transaction=True)
async def test_a_failed_refresh_for_an_agent_asks_again_for_the_agents_credential(
    endpoint: _TokenEndpoint, member: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(TenantConnector, "credential_holder", lambda self: CredentialHolder.AGENT)
    endpoint.status = 400
    connector = await sync_to_async(_connector)()
    store = _Store(_pair(-60), "pasted")
    bot = object()
    assert await connector_credential(connector, store, member, agent=bot) == "pasted"
    assert store.asked == [bot, bot]


@pytest.mark.parametrize("current", ["same", None], ids=["unchanged", "signed-out"])
@pytest.mark.django_db(transaction=True)
async def test_a_failed_refresh_nobody_else_answered_raises(
    endpoint: _TokenEndpoint, member: Any, current: str | None
) -> None:
    endpoint.status = 400
    connector = await sync_to_async(_connector)()
    pair = _pair(-60)
    store = _Store(pair, pair if current == "same" else None)
    with pytest.raises(httpx2.HTTPStatusError):
        await connector_credential(connector, store, member)
    assert store.saved == []


@pytest.mark.django_db(transaction=True)
async def test_a_due_pair_that_cannot_refresh_raises(endpoint: _TokenEndpoint, member: Any) -> None:
    connector = await sync_to_async(_connector)()
    pair = TokenPair(
        access_token="stale",
        refresh_token="old-refresh",
        expires_at=datetime.now(UTC) - timedelta(seconds=60),
    )
    with pytest.raises(NotImplementedError):
        await connector_credential(connector, _Store(pair), member)
