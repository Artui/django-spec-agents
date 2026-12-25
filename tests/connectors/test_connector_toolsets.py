from __future__ import annotations

import importlib
import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx2
import pytest
from asgiref.sync import sync_to_async
from django.contrib.auth.models import AbstractBaseUser
from django.core.handlers.asgi import ASGIHandler
from django.urls import path
from django_service_specs import Parameter, Parameters, ServiceSpec, Unrestricted
from django_spec_mcp import MCPServer
from django_spec_mcp.auth.backends.allow_any_backend import AllowAnyBackend
from pydantic_ai import Agent
from pydantic_ai.mcp import MCPToolset
from pydantic_ai.models.test import TestModel

from django_spec_agents import AgentDeps
from django_spec_agents.connectors import (
    ConnectorToolset,
    ConnectorUrlRefusedError,
    TokenPair,
    connector_server_toolset,
    connector_toolsets,
    connector_view_toolset,
)
from django_spec_agents.connectors.connector_http_client import connector_http_client
from django_spec_agents.connectors.types.credential import Credential
from tests.connectors.conftest import request_as
from tests.connectors.testapp.models import PersonalAndTeamPolicy, TenantConnector

URL = "https://mcp.example.com/mcp/"
server_module = importlib.import_module("django_spec_agents.connectors.utils")


def _echo(*, word: str) -> dict[str, Any]:
    """Echo a word."""
    return {"word": word}


_SERVER = MCPServer(name="remote", auth_backend=AllowAnyBackend())
_SERVER.register_tool(
    ServiceSpec(
        service=_echo,
        reads=Parameters.of(Parameter("word", "string", required=True)),
        permissions=[Unrestricted()],
        atomic=False,
    ),
    name="echo",
    description="Echo a word.",
)
urlpatterns = [path("mcp/", _SERVER.async_urls)]


class _Wire:
    """An ASGI app around the MCP server: records each request and sets a cookie on each answer."""

    def __init__(self) -> None:
        self.app = ASGIHandler()
        self.requests: list[dict[str, str]] = []

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        self.requests.append({k.decode(): v.decode() for k, v in scope["headers"]})

        async def set_cookie(message: dict[str, Any]) -> None:
            if message["type"] == "http.response.start":
                cookie = (b"set-cookie", b"session=from-the-server; Path=/")
                message = {**message, "headers": [*message["headers"], cookie]}
            await send(message)

        await self.app(scope, receive, set_cookie)


class _Store:
    def __init__(self, tokens: dict[str | None, str | None]) -> None:
        self.tokens = tokens
        self.asked: list[tuple[int, str | None]] = []

    async def get(self, connector: Any, user: Any) -> Credential | None:
        username = None if user is None else user.username
        self.asked.append((connector.pk, username))
        return self.tokens[username]

    async def save(self, connector: Any, user: Any, credential: Credential) -> None: ...

    async def revoke(self, connector: Any, user: Any) -> None: ...

    async def revoke_all(self, connector: Any) -> None: ...


@pytest.fixture
def wire(settings: Any, monkeypatch: pytest.MonkeyPatch) -> _Wire:
    settings.ROOT_URLCONF = __name__
    wire = _Wire()
    transport = httpx2.ASGITransport(app=wire)
    monkeypatch.setattr(
        server_module,
        "connector_http_client",
        lambda url_policy: connector_http_client(url_policy, lambda: transport),
    )
    return wire


def _connector(**fields: Any) -> TenantConnector:
    return TenantConnector.objects.create(name="remote", url=URL, **fields)


async def _run(toolset: Any, user: AbstractBaseUser) -> None:
    agent = Agent(TestModel(call_tools=[]), toolsets=[toolset], deps_type=AgentDeps)
    await agent.run("go", deps=AgentDeps(user=user))


def _built(
    policy: PersonalAndTeamPolicy, user: AbstractBaseUser, store: _Store
) -> Callable[[], Awaitable[list[Any]]]:
    return sync_to_async(lambda: connector_toolsets(policy, request_as(user), store, claimed=()))


@pytest.mark.parametrize(
    ("url", "host"),
    [(URL, "mcp.example.com"), ("https://93.184.216.34/mcp/", "93.184.216.34")],
    ids=["by-name", "by-address"],
)
@pytest.mark.django_db(transaction=True)
async def test_each_run_connects_with_its_own_users_credential_and_no_cookie(
    wire: _Wire, policy: PersonalAndTeamPolicy, member: Any, other: Any, url: str, host: str
) -> None:
    await sync_to_async(lambda: TenantConnector.objects.create(name="remote", url=url))()
    store = _Store({"member": "member-token", "other": "other-token"})
    [toolset] = await _built(policy, member, store)()

    await _run(toolset, member)
    first = len(wire.requests)
    await _run(toolset, other)

    assert first and len(wire.requests) > first
    assert {r.get("authorization") for r in wire.requests[:first]} == {"Bearer member-token"}
    assert {r.get("authorization") for r in wire.requests[first:]} == {"Bearer other-token"}
    assert [r for r in wire.requests if "cookie" in r] == []
    assert {r["host"] for r in wire.requests} == {host}


@pytest.mark.django_db(transaction=True)
async def test_a_shared_connector_with_no_key_connects_with_none(
    wire: _Wire, policy: PersonalAndTeamPolicy, member: Any
) -> None:
    await sync_to_async(_connector)(shared_credential=True)
    [toolset] = await _built(policy, member, _Store({None: None}))()

    await _run(toolset, member)

    assert wire.requests
    assert [r for r in wire.requests if "authorization" in r] == []


@pytest.mark.django_db(transaction=True)
async def test_a_name_that_rebinds_to_loopback_after_the_save_leaves_the_run_unasked(
    wire: _Wire,
    policy: PersonalAndTeamPolicy,
    member: Any,
    dns: dict[str, list[str]],
    caplog: pytest.LogCaptureFixture,
) -> None:
    await sync_to_async(_connector)()
    [toolset] = await _built(policy, member, _Store({"member": "member-token"}))()
    dns["mcp.example.com"] = ["127.0.0.1"]

    await _run(toolset, member)

    assert wire.requests == []
    [record] = [r for r in caplog.records if "left the run" in r.getMessage()]
    assert (record.name, record.levelno) == (ConnectorToolset.__module__, logging.WARNING)
    assert "(mcp.example.com)" in record.getMessage()
    assert record.exc_info is not None
    assert _chain_holds(record.exc_info[1], ConnectorUrlRefusedError)


@pytest.mark.parametrize(
    ("shared", "asked", "token"),
    [(True, None, "team-key"), (False, "member", "member-token")],
    ids=["shared", "per-member"],
)
@pytest.mark.django_db(transaction=True)
async def test_a_shared_credential_connector_asks_the_store_for_no_user(
    wire: _Wire,
    policy: PersonalAndTeamPolicy,
    member: Any,
    shared: bool,
    asked: str | None,
    token: str,
) -> None:
    connector = await sync_to_async(_connector)(shared_credential=shared)
    store = _Store({None: "team-key", "member": "member-token"})
    [toolset] = await _built(policy, member, store)()

    await _run(toolset, member)

    assert store.asked == [(connector.pk, asked)]
    assert {r.get("authorization") for r in wire.requests} == {f"Bearer {token}"}


def _chain_holds(error: BaseException, kind: type[BaseException]) -> bool:
    if isinstance(error, kind):
        return True
    nested = [*getattr(error, "exceptions", ()), error.__cause__, error.__context__]
    return any(_chain_holds(e, kind) for e in nested if e is not None)


def test_one_toolset_per_enabled_visible_connector_keyed_by_its_pk(
    policy: PersonalAndTeamPolicy, member: Any, other: Any
) -> None:
    team = _connector()
    mine = _connector(owner=member)
    _connector(owner=member, enabled=False)
    _connector(owner=other)

    toolsets = connector_toolsets(policy, request_as(member), _Store({}), claimed=())

    assert [t.id for t in toolsets] == [f"connector-{team.pk}", f"connector-{mine.pk}"]
    assert all(isinstance(t, ConnectorToolset) for t in toolsets)
    assert all(isinstance(t.wrapped, MCPToolset) for t in toolsets)
    assert not any(t.wrapped.include_instructions for t in toolsets)
    clients = [t.wrapped._client_options["http_client"] for t in toolsets]
    assert clients[0] is not clients[1]


def test_the_id_stays_the_key_when_the_url_changes(
    policy: PersonalAndTeamPolicy, member: Any, dns: dict[str, list[str]]
) -> None:
    connector = _connector(owner=member)
    dns["other.example.com"] = ["93.184.216.35"]
    moved = TenantConnector.objects.filter(pk=connector.pk)
    moved.update(url="https://other.example.com/mcp/")

    [toolset] = connector_toolsets(policy, request_as(member), _Store({}), claimed=())

    assert toolset.id == f"connector-{connector.pk}"
    assert "example" not in (toolset.id or "")


class _UnsavedPolicy(PersonalAndTeamPolicy):
    def visible(self, request: Any) -> list[TenantConnector]:
        return [TenantConnector(name="remote", url=URL)]


def test_an_unsaved_connector_is_refused(member: Any) -> None:
    with pytest.raises(ValueError, match="saved before"):
        connector_toolsets(_UnsavedPolicy(), request_as(member), _Store({}), claimed=())


class _ReversedPolicy(PersonalAndTeamPolicy):
    def visible(self, request: Any) -> list[TenantConnector]:
        return list(reversed(super().visible(request)))


def test_a_policy_that_lists_the_rows_in_another_order_gives_the_same_prefixes(
    member: Any,
) -> None:
    first = _connector()
    second = _connector(owner=member)

    toolsets = connector_toolsets(_ReversedPolicy(), request_as(member), _Store({}), claimed=())

    assert [(t.id, t.prefix) for t in toolsets] == [
        (f"connector-{second.pk}", f"remote_{second.pk}"),
        (f"connector-{first.pk}", "remote"),
    ]


async def _list_twice(toolset: Any) -> None:
    for _ in range(2):
        async with toolset:
            await toolset.list_resources()


@pytest.mark.django_db(transaction=True)
async def test_the_static_credential_toolset_is_guarded_and_keeps_no_cookie(
    wire: _Wire, member: Any, dns: dict[str, list[str]]
) -> None:
    connector = await sync_to_async(_connector)()
    toolset = await connector_view_toolset(connector, _Store({"member": "static"}), member)

    await _list_twice(toolset.wrapped)

    assert toolset.wrapped.id == f"connector-{connector.pk}"
    assert toolset.wrapped.include_instructions is False
    assert {r.get("authorization") for r in wire.requests} == {"Bearer static"}
    assert len(wire.requests) >= 2
    assert [r for r in wire.requests if "cookie" in r] == []
    dns["mcp.example.com"] = ["127.0.0.1"]
    with pytest.raises(BaseException) as raised:
        await _list_twice(connector_server_toolset(connector, "static"))
    assert _chain_holds(raised.value, ConnectorUrlRefusedError)


@pytest.mark.django_db(transaction=True)
async def test_a_client_the_caller_passes_carries_the_connection_and_stays_open(
    wire: _Wire,
) -> None:
    connector = await sync_to_async(_connector)()
    client = server_module.connector_http_client(type(connector).url_policy())

    await _list_twice(connector_server_toolset(connector, "static", http_client=client))

    assert {r.get("authorization") for r in wire.requests} == {"Bearer static"}
    assert not client.is_closed
    await client.aclose()


def test_an_unsaved_connector_builds_a_toolset_without_a_connector_id() -> None:
    toolset = connector_server_toolset(TenantConnector(name="remote", url=URL), "token")

    assert isinstance(toolset, MCPToolset)
    assert not (toolset.id or "").startswith("connector-")


@pytest.mark.django_db
def test_a_run_template_is_built_with_the_static_credential_builder(
    policy: PersonalAndTeamPolicy, member: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    built: list[tuple[Any, Any]] = []

    def build(connector: Any, auth: Any) -> Any:
        built.append((connector, auth))
        return connector_server_toolset(connector, auth)

    module = importlib.import_module("django_spec_agents.connectors.connector_toolsets")
    monkeypatch.setattr(module, "connector_server_toolset", build)
    connector = _connector()

    [toolset] = connector_toolsets(policy, request_as(member), _Store({}), claimed=())

    [(passed, auth)] = built
    assert passed == connector
    assert callable(auth)
    assert toolset.wrapped.id == f"connector-{connector.pk}"


class _Fresh(TokenPair):
    async def refresh(self, client: httpx2.AsyncClient) -> TokenPair:
        return TokenPair(access_token="fresh")


class _PairStore:
    def __init__(self) -> None:
        self.saved: list[tuple[Any, Any]] = []

    async def get(self, connector: Any, user: Any) -> Credential | None:
        due = datetime.now(UTC) - timedelta(minutes=1)
        return _Fresh(access_token="stale", refresh_token="r", expires_at=due)

    async def save(self, connector: Any, user: Any, credential: Any) -> None:
        self.saved.append((user, credential))


@pytest.mark.django_db(transaction=True)
async def test_a_view_route_refreshes_a_token_pair_as_a_run_does(wire: _Wire, member: Any) -> None:
    connector = await sync_to_async(_connector)()
    store = _PairStore()

    toolset = await connector_view_toolset(connector, store, member)
    await _list_twice(toolset.wrapped)

    assert {r.get("authorization") for r in wire.requests} == {"Bearer fresh"}
    assert store.saved == [(member, TokenPair(access_token="fresh"))]
