from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

import httpx2
from pydantic_ai import RunContext
from pydantic_ai.toolsets import AbstractToolset

from django_spec_agents.connectors.abstract_connector import AbstractConnector
from django_spec_agents.connectors.utils import mcp_server_toolset, server_toolset_and_client


def connector_server_toolset(
    connector: AbstractConnector,
    auth: httpx2.Auth
    | str
    | Callable[[RunContext[Any]], Awaitable[httpx2.Auth | str | None]]
    | None,
    *,
    http_client: httpx2.AsyncClient | None = None,
) -> AbstractToolset[Any]:
    """The connector's `MCPToolset`: its guarded cookieless client, no server instructions.

    `auth` is a bearer string, an `httpx2.Auth`, `None`, or `connector_auth`'s function of the
    run; a token pair goes through `connector_credential` first. A saved connector's id is
    `connector-<pk>`. `MCPToolset` borrows its client and never closes it: pass
    `http_client`, built by `connector_http_client` with the connector's `url_policy()`, and
    close it when you are done (`async with connector_http_client(...) as client`). Without
    one the toolset gets a new client that nothing closes. The toolsets of
    `connector_toolsets` and `connector_view_toolset` close the clients they build.
    """
    if http_client is None:
        return server_toolset_and_client(connector, auth)[0]
    return mcp_server_toolset(connector, auth, http_client)
