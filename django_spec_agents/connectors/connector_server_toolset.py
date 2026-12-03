from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

import httpx2
from pydantic_ai import RunContext
from pydantic_ai.toolsets import AbstractToolset

from django_spec_agents.connectors.abstract_connector import AbstractConnector
from django_spec_agents.connectors.connector_http_client import connector_http_client


def connector_server_toolset(
    connector: AbstractConnector,
    auth: httpx2.Auth
    | str
    | Callable[[RunContext[Any]], Awaitable[httpx2.Auth | str | None]]
    | None,
) -> AbstractToolset[Any]:
    """The connector's `MCPToolset`: its guarded cookieless client, no server instructions.

    `auth` is a bearer string, an `httpx2.Auth`, `None`, or `connector_auth`'s function of the
    run; a token pair goes through `connector_credential` first. A saved connector's id is
    `connector-<pk>`. Runs and the routes build every connection here.
    """
    # Optional dependency: `pydantic_ai.mcp` needs fastmcp, which only the extra installs.
    from pydantic_ai.mcp import MCPToolset

    return MCPToolset(
        connector.url,
        id=None if connector.pk is None else f"connector-{connector.pk}",
        auth=auth,
        http_client=connector_http_client(type(connector).url_policy()),
        include_instructions=False,
    )
