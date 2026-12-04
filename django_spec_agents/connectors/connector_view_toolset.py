from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

import httpx2

from django_spec_agents.connectors.abstract_connector import AbstractConnector
from django_spec_agents.connectors.connector_credential import connector_credential
from django_spec_agents.connectors.connector_prefix import connector_prefix
from django_spec_agents.connectors.connector_server_toolset import server_toolset_and_client
from django_spec_agents.connectors.connector_toolset import ConnectorToolset
from django_spec_agents.connectors.types.credential_store import CredentialStore


async def connector_view_toolset(
    connector: AbstractConnector, store: CredentialStore, user: Any
) -> ConnectorToolset:
    """The connector as `user` reads its views: `read_view` on it, never on the toolset it wraps.

    It connects with what `connector_credential` resolves for `user`, as a run does: a token
    pair is refreshed and saved back first. The caller checks, on every request,
    that the connector is one `policy.visible` lists and is enabled. The toolset owns its
    connection's client and closes it when its outermost `async with` exits, so it serves
    one view load: enter it, read, and build a new one for the next load.
    """
    credential = await connector_credential(connector, store, user)
    server, client = server_toolset_and_client(connector, credential)
    return _ViewToolset(
        server,
        connector_id=str(connector.pk),
        prefix=connector_prefix(connector, set()),
        host=urlsplit(connector.url).hostname or "",
        allowed=connector.get_allowed_tools(),
        approved=frozenset(connector.get_approved_tools()),
        always_allowed=frozenset(),
        claimed=frozenset(),
        limits=type(connector).connector_limits(),
        client=client,
    )


@dataclass
class _ViewToolset(ConnectorToolset):
    client: httpx2.AsyncClient

    async def __aexit__(self, *args: Any) -> bool | None:
        """Closes the client on the outermost exit, by the nested and failed-connect tests."""
        try:
            return await super().__aexit__(*args)
        finally:
            if not self._entries:
                await self.client.aclose()
