from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit

from asgiref.sync import sync_to_async
from django.http import HttpRequest

from django_spec_agents.connectors.abstract_connector import AbstractConnector
from django_spec_agents.connectors.connector_credential import connector_credential
from django_spec_agents.connectors.connector_not_connected_error import ConnectorNotConnectedError
from django_spec_agents.connectors.connector_prefix import connector_prefix
from django_spec_agents.connectors.connector_toolset import ConnectorToolset
from django_spec_agents.connectors.connector_unavailable_reason import (
    connector_unavailable_reason,
)
from django_spec_agents.connectors.connector_view_refused_error import ConnectorViewRefusedError
from django_spec_agents.connectors.types.connector_policy import ConnectorPolicy
from django_spec_agents.connectors.types.credential_holder import CredentialHolder
from django_spec_agents.connectors.types.credential_store import CredentialStore
from django_spec_agents.connectors.utils import ClientOwningToolset, server_toolset_and_client


async def connector_view_toolset(
    connector: AbstractConnector,
    store: CredentialStore,
    user: Any,
    *,
    policy: ConnectorPolicy[Any] | None = None,
    request: HttpRequest | None = None,
) -> ConnectorToolset:
    """The connector as `user` reads its views: `read_view` on it, never on the toolset it wraps.

    It connects with what `connector_credential` resolves for `user`, as a run does: a token
    pair is refreshed and saved back first. The caller checks, on every request,
    that the connector is one `policy.visible` lists and is enabled. Given `policy` and `request`,
    always both, it asks the policy's optional `unavailable_reason` first, and a connector with a
    reason raises `ConnectorViewRefusedError`, which never says the reason. The toolset owns its
    connection's client and closes it when its outermost `async with` exits, so it serves
    one view load: enter it, read, and build a new one for the next load; entering it again
    raises `ConnectorViewRefusedError`. A connector that is not shared whose store
    holds nothing for `user` raises `ConnectorNotConnectedError` before connecting; a shared
    one connects with `None`, as a public server needs no credential. It is
    always `user`'s own view: a credential a named agent holds is never used for one.
    """
    if (policy is None) != (request is None):
        raise TypeError("connector_view_toolset takes `policy` and `request` together.")
    if policy is not None and request is not None:
        ask = sync_to_async(connector_unavailable_reason, thread_sensitive=True)
        if await ask(policy, request, connector) is not None:
            raise ConnectorViewRefusedError("This connector cannot be used right now.")
    credential = await connector_credential(connector, store, user)
    if credential is None and connector.credential_holder() is not CredentialHolder.SHARED:
        raise ConnectorNotConnectedError(connector)
    server, client = server_toolset_and_client(connector, credential)
    return ClientOwningToolset(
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
