from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Self, TypeAlias

import anyio
import httpx2
from pydantic_ai import RunContext
from pydantic_ai.toolsets import AbstractToolset

from django_spec_agents.connectors.abstract_connector import AbstractConnector
from django_spec_agents.connectors.connector_http_client import connector_http_client
from django_spec_agents.connectors.connector_toolset import ConnectorToolset
from django_spec_agents.connectors.connector_view_refused_error import ConnectorViewRefusedError

ServerAuth: TypeAlias = (
    httpx2.Auth | str | Callable[[RunContext[Any]], Awaitable[httpx2.Auth | str | None]] | None
)


def mcp_server_toolset(
    connector: AbstractConnector, auth: ServerAuth, client: httpx2.AsyncClient
) -> AbstractToolset[Any]:
    """The connector's `MCPToolset`; it borrows `client`, and a server's refusal spends no retry."""
    from pydantic_ai.mcp import MCPToolset  # noqa: PLC0415 - the [connectors] extra

    return MCPToolset(
        connector.url,
        id=None if connector.pk is None else f"connector-{connector.pk}",
        auth=auth,
        http_client=client,
        include_instructions=False,
        tool_error_behavior="failed",
    )


def server_toolset_and_client(
    connector: AbstractConnector, auth: ServerAuth
) -> tuple[AbstractToolset[Any], httpx2.AsyncClient]:
    client = connector_http_client(type(connector).url_policy())
    return mcp_server_toolset(connector, auth, client), client


@dataclass
class ClientOwningToolset(ConnectorToolset):
    """A connector toolset that closes its connection's client on its outermost exit, then
    refuses to be entered again. A template that has not connected holds none."""

    client: httpx2.AsyncClient | None = None

    async def __aenter__(self) -> Self:
        if self.client is not None and self.client.is_closed:
            raise ConnectorViewRefusedError(
                "This connector toolset closed its client when it exited; build a new one."
            )
        try:
            return await super().__aenter__()
        except BaseException:
            if self.client is not None:
                with anyio.CancelScope(shield=True):
                    await self.client.aclose()
            raise

    async def __aexit__(self, *args: Any) -> bool | None:
        """Closes the client after the session exits, even when that exit raises."""
        try:
            return await super().__aexit__(*args)
        finally:
            if not self._entries and self.client is not None:
                with anyio.CancelScope(shield=True):
                    await self.client.aclose()
