from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

import httpx2
from pydantic_ai import RunContext
from pydantic_ai.toolsets import AbstractToolset

from django_spec_agents.connectors.abstract_connector import AbstractConnector
from django_spec_agents.connectors.connector_http_client import connector_http_client


def server_toolset_and_client(
    connector: AbstractConnector,
    auth: httpx2.Auth
    | str
    | Callable[[RunContext[Any]], Awaitable[httpx2.Auth | str | None]]
    | None,
) -> tuple[AbstractToolset[Any], httpx2.AsyncClient]:
    """The toolset and the client it borrows and never closes; late import: fastmcp's extra."""
    from pydantic_ai.mcp import MCPToolset

    client = connector_http_client(type(connector).url_policy())
    toolset = MCPToolset(
        connector.url,
        id=None if connector.pk is None else f"connector-{connector.pk}",
        auth=auth,
        http_client=client,
        include_instructions=False,
    )
    return toolset, client
