from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit

from django_spec_agents.connectors.abstract_connector import AbstractConnector
from django_spec_agents.connectors.connector_credential import connector_credential
from django_spec_agents.connectors.connector_prefix import connector_prefix
from django_spec_agents.connectors.connector_server_toolset import connector_server_toolset
from django_spec_agents.connectors.connector_toolset import ConnectorToolset
from django_spec_agents.connectors.types.credential_store import CredentialStore


async def connector_view_toolset(
    connector: AbstractConnector, store: CredentialStore, user: Any
) -> ConnectorToolset:
    """The connector as `user` reads its views: `read_view` on it, never on the toolset it wraps.

    It connects with what `connector_credential` resolves for `user`, as a run does: a token
    pair is refreshed and saved back first. The caller checks, on every request,
    that the connector is one `policy.visible` lists and is enabled.
    """
    credential = await connector_credential(connector, store, user)
    return ConnectorToolset(
        connector_server_toolset(connector, credential),
        connector_id=str(connector.pk),
        prefix=connector_prefix(connector, set()),
        host=urlsplit(connector.url).hostname or "",
        allowed=connector.get_allowed_tools(),
        approved=frozenset(connector.get_approved_tools()),
        always_allowed=frozenset(),
        claimed=frozenset(),
        limits=type(connector).connector_limits(),
    )
