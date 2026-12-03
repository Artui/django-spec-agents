from __future__ import annotations

from collections.abc import Awaitable, Callable, Collection
from typing import Any
from urllib.parse import urlsplit

from django.http import HttpRequest
from pydantic_ai import RunContext
from pydantic_ai.toolsets import AbstractToolset

from django_spec_agents.connectors.abstract_connector import AbstractConnector
from django_spec_agents.connectors.connector_prefix import connector_prefix
from django_spec_agents.connectors.connector_server_toolset import connector_server_toolset
from django_spec_agents.connectors.connector_toolset import ConnectorToolset
from django_spec_agents.connectors.credential_user import credential_user
from django_spec_agents.connectors.types.connector_policy import ConnectorPolicy
from django_spec_agents.connectors.types.credential import Credential
from django_spec_agents.connectors.types.credential_store import CredentialStore


def connector_toolsets(
    policy: ConnectorPolicy[Any],
    request: HttpRequest,
    store: CredentialStore,
    *,
    claimed: Collection[str],
) -> list[AbstractToolset[Any]]:
    """One [`ConnectorToolset`][django_spec_agents.connectors.ConnectorToolset] per enabled
    connector the caller sees, each run connecting as its user.

    Each wraps the `MCPToolset` that `connector_server_toolset` builds, as the view route's does,
    whose id is `connector-<pk>`, never derived from the URL. Its
    `auth` asks `store` for the credential of the run's `ctx.deps.user`, or of `None` for a
    `shared_credential` connector, so every run opens its own session; a `None` credential
    connects with none. Each connector has its own client, whose transport refuses an address
    the model's `url_policy` refuses at connect time. Server instructions are left out.

    A server tool is offered as `<prefix>__<name>` only when the connector allows it, its
    name and schema hash are in the approved snapshot, the offered name fits
    `^[a-zA-Z0-9_-]{1,64}$`, and no name in `claimed` (every tool name the host already
    offers) has it. The prefix is the connector's name, lowercased, every run of other
    characters an underscore, at most 24 characters (`connector` when nothing is left), with
    `_<pk>` added while an earlier-saved connector of this call holds it, so the order
    `policy.visible` lists them in never changes a prefix. Every offered tool asks for
    approval on every call, unless its name is in the connector's always-allowed tools and both
    `policy.can_write` and `policy.can_always_allow` admit it for this request. Needs the
    `[connectors]` extra; call it per request.
    """
    enabled = [connector for connector in policy.visible(request) if connector.enabled]
    if any(connector.pk is None for connector in enabled):
        raise ValueError("A connector is saved before it reaches a run.")
    prefixes: dict[int, str] = {}
    for connector in sorted(enabled, key=lambda c: c.pk):
        prefixes[connector.pk] = connector_prefix(connector, set(prefixes.values()))
    toolsets: list[AbstractToolset[Any]] = []
    for connector in enabled:
        prefix = prefixes[connector.pk]
        always = (
            connector.get_always_allowed_tools() if policy.can_write(request, connector) else ()
        )
        toolsets.append(
            ConnectorToolset(
                connector_server_toolset(connector, _auth_for(connector, store)),
                connector_id=str(connector.pk),
                prefix=prefix,
                host=urlsplit(connector.url).hostname or "",
                allowed=connector.get_allowed_tools(),
                approved=frozenset(connector.get_approved_tools()),
                always_allowed=frozenset(
                    name for name in always if policy.can_always_allow(request, connector, name)
                ),
                claimed=frozenset(claimed),
                limits=type(connector).connector_limits(),
            )
        )
    return toolsets


def _auth_for(
    connector: AbstractConnector, store: CredentialStore
) -> Callable[[RunContext[Any]], Awaitable[Credential | None]]:
    async def auth(ctx: RunContext[Any]) -> Credential | None:
        return await store.get(connector, credential_user(connector, ctx.deps.user))

    return auth
