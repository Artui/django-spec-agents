from __future__ import annotations

import inspect
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Self, TypeAlias

import anyio
import httpx2
from django.http import HttpRequest
from pydantic_ai import RunContext
from pydantic_ai.toolsets import AbstractToolset

from django_spec_agents.connectors.abstract_connector import AbstractConnector
from django_spec_agents.connectors.connector_http_client import connector_http_client
from django_spec_agents.connectors.connector_toolset import ConnectorToolset
from django_spec_agents.connectors.connector_view_refused_error import ConnectorViewRefusedError
from django_spec_agents.connectors.types.connector_policy import ConnectorPolicy

ServerAuth: TypeAlias = (
    httpx2.Auth | str | Callable[[RunContext[Any]], Awaitable[httpx2.Auth | str | None]] | None
)


def sync_answer(answer: Any) -> Any:
    """What a sync policy method answered; an awaitable is no yes, and a coroutine is closed."""
    if not inspect.isawaitable(answer):
        return answer
    if inspect.iscoroutine(answer):
        answer.close()
    return False


def stored_tool_can_always_allow(
    policy: ConnectorPolicy[Any], request: HttpRequest, connector: AbstractConnector, name: str
) -> bool:
    """`connector_can_always_allow` of every entry stored as `name`; with none, only by name."""
    from django_spec_agents.connectors.connector_can_always_allow import (  # noqa: PLC0415 - it imports this module
        connector_can_always_allow,
    )

    if getattr(policy, "can_always_allow_tool", None) is None:
        return bool(sync_answer(policy.can_always_allow(request, connector, name)))
    stored = [tool for tool in connector.get_approved_tools() if tool.name == name]
    return bool(stored) and all(
        connector_can_always_allow(policy, request, connector, tool) for tool in stored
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
            await self._close_client()
            raise

    async def __aexit__(self, *args: Any) -> bool | None:
        """Closes the client after the session exits, even when that exit fails or is cancelled."""
        try:
            return await super().__aexit__(*args)
        finally:
            if not self._entries:
                await self._close_client()

    async def _close_client(self) -> None:
        """A failure is logged, so it never replaces what the entry or the exit is raising."""
        if self.client is None:
            return
        with anyio.CancelScope(shield=True):
            try:
                await self.client.aclose()
            except Exception as error:
                self._unclosed(error)
