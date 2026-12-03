from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

import httpx2
from pydantic_ai import RunContext

from django_spec_agents.connectors.abstract_connector import AbstractConnector
from django_spec_agents.connectors.connector_credential import connector_credential
from django_spec_agents.connectors.types.credential_store import CredentialStore


def connector_auth(
    connector: AbstractConnector, store: CredentialStore
) -> Callable[[RunContext[Any]], Awaitable[httpx2.Auth | str | None]]:
    """The `auth` for `connector`'s `MCPToolset`: each run connects as its `ctx.deps.user`.

    It is [`connector_credential`][django_spec_agents.connectors.connector_credential] for
    the run's user, so a token pair is refreshed and saved back before the run connects,
    and `MCPToolset` only ever receives a bearer string, an `httpx2.Auth` or `None`.
    """

    async def auth(ctx: RunContext[Any]) -> httpx2.Auth | str | None:
        return await connector_credential(connector, store, ctx.deps.user)

    return auth
