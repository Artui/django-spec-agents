from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

import httpx2
from pydantic_ai import RunContext

from django_spec_agents.connectors.abstract_connector import AbstractConnector
from django_spec_agents.connectors.connector_credential import connector_credential
from django_spec_agents.connectors.connector_not_connected_error import ConnectorNotConnectedError
from django_spec_agents.connectors.types.credential_store import CredentialStore
from django_spec_agents.utils import acting_agent, is_impersonation

IMPERSONATED = "nobody's connector is used in a run logged in as somebody else"


def connector_auth(
    connector: AbstractConnector, store: CredentialStore
) -> Callable[[RunContext[Any]], Awaitable[httpx2.Auth | str | None]]:
    """The `auth` for `connector`'s `MCPToolset`: each run connects as its own credential's holder.

    It is [`connector_credential`][django_spec_agents.connectors.connector_credential] for
    the run's user, and for the named agent it acts as, so a token pair is refreshed and saved
    back before the run connects, and `MCPToolset` only ever receives a bearer string, an
    `httpx2.Auth` or `None`. A run logged in as somebody else raises
    `ConnectorNotConnectedError`, and the store is not asked.
    """

    async def auth(ctx: RunContext[Any]) -> httpx2.Auth | str | None:
        if is_impersonation(getattr(ctx.deps, "principal", None)):
            raise ConnectorNotConnectedError(connector, IMPERSONATED)
        _, agent = acting_agent(ctx.deps) or (None, None)
        return await connector_credential(connector, store, ctx.deps.user, agent=agent)

    return auth
