from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from django.http import HttpRequest
from pydantic_ai import RunContext
from pydantic_ai.toolsets import AbstractToolset

from django_spec_agents.connectors.abstract_connector import AbstractConnector
from django_spec_agents.connectors.connector_http_client import connector_http_client
from django_spec_agents.connectors.types.connector_policy import ConnectorPolicy
from django_spec_agents.connectors.types.credential import Credential
from django_spec_agents.connectors.types.credential_store import CredentialStore


def connector_toolsets(
    policy: ConnectorPolicy[Any], request: HttpRequest, store: CredentialStore
) -> list[AbstractToolset[Any]]:
    """One `MCPToolset` per enabled connector the caller sees, each run connecting as its user.

    The toolset's id is `connector-<pk>`, never derived from the URL. Its `auth` asks `store`
    for the credential of the run's `ctx.deps.user`, so every run opens its own session as
    its own user; a `None` credential connects with none. Each connector has its own client,
    whose transport refuses an address the model's `url_policy` refuses at connect time.
    Server instructions are left out. Needs the `[connectors]` extra; call it per request.
    """
    # Optional dependency: `pydantic_ai.mcp` needs fastmcp, which only the extra installs.
    from pydantic_ai.mcp import MCPToolset

    toolsets: list[AbstractToolset[Any]] = []
    for connector in policy.visible(request):
        if not connector.enabled:
            continue
        if connector.pk is None:
            raise ValueError("A connector is saved before it reaches a run.")
        toolsets.append(
            MCPToolset(
                connector.url,
                id=f"connector-{connector.pk}",
                auth=_auth_for(connector, store),
                http_client=connector_http_client(type(connector).url_policy()),
                include_instructions=False,
            )
        )
    return toolsets


def _auth_for(
    connector: AbstractConnector, store: CredentialStore
) -> Callable[[RunContext[Any]], Awaitable[Credential | None]]:
    async def auth(ctx: RunContext[Any]) -> Credential | None:
        return await store.get(connector, ctx.deps.user)

    return auth
