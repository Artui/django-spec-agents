from __future__ import annotations

from collections.abc import Awaitable, Callable, Collection
from dataclasses import dataclass, replace
from typing import Any
from urllib.parse import urlsplit

import httpx2
from django.http import HttpRequest
from pydantic_ai import RunContext
from pydantic_ai.toolsets import AbstractToolset

from django_spec_agents.connectors.abstract_connector import AbstractConnector
from django_spec_agents.connectors.connector_auth import connector_auth
from django_spec_agents.connectors.connector_prefix import connector_prefix
from django_spec_agents.connectors.connector_server_toolset import connector_server_toolset
from django_spec_agents.connectors.connector_toolset import ConnectorToolset
from django_spec_agents.connectors.types.connector_policy import ConnectorPolicy
from django_spec_agents.connectors.types.credential_store import CredentialStore
from django_spec_agents.connectors.utils import ClientOwningToolset, server_toolset_and_client


def connector_toolsets(
    policy: ConnectorPolicy[Any],
    request: HttpRequest,
    store: CredentialStore,
    *,
    claimed: Collection[str],
) -> list[AbstractToolset[Any]]:
    """One [`ConnectorToolset`][django_spec_agents.connectors.ConnectorToolset] per enabled
    connector the caller sees, each run connecting as its user.

    Each wraps the `MCPToolset` that `connector_server_toolset` builds, as a view route's
    does, whose id is `connector-<pk>`, never derived from the URL. Its `auth` is
    `connector_auth`: the credential `store` holds for the run's `ctx.deps.user`, or for
    `None` on a `shared_credential` connector, a token pair refreshed and saved back first,
    so every run opens its own session; a `None` credential connects with none. Each run
    connects on a client of its own, whose transport refuses an address the model's
    `url_policy` refuses at connect time, closed when the run's toolset exits, a failed
    connect or a cancelled run included. Server instructions are left out.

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
        auth = connector_auth(connector, store)
        toolsets.append(
            _RunToolset(
                connector_server_toolset(connector, auth),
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
                connector=connector,
                auth=auth,
            )
        )
    return toolsets


@dataclass(kw_only=True)
class _RunToolset(ClientOwningToolset):
    connector: AbstractConnector
    auth: Callable[[RunContext[Any]], Awaitable[httpx2.Auth | str | None]]

    async def for_run(self, ctx: RunContext[Any]) -> ConnectorToolset:
        """The run's copy, on a client of its own that it closes; a cancelled resolve closes it."""
        server, client = server_toolset_and_client(self.connector, self.auth)
        try:
            wrapped = await server.for_run(ctx)
        except BaseException as exc:
            await client.aclose()
            if not isinstance(exc, Exception):
                raise
            unreachable = replace(self)
            unreachable._left(during="resolving its credential")
            return unreachable
        return replace(self, wrapped=wrapped, client=client)
