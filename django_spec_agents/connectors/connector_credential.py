from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import httpx2

from django_spec_agents.connectors.abstract_connector import AbstractConnector
from django_spec_agents.connectors.connector_http_client import connector_http_client
from django_spec_agents.connectors.credential_user import credential_user
from django_spec_agents.connectors.types.credential import Credential
from django_spec_agents.connectors.types.credential_store import CredentialStore
from django_spec_agents.connectors.types.token_pair import TokenPair

_LEEWAY = timedelta(seconds=60)


async def connector_credential(
    connector: AbstractConnector, store: CredentialStore, user: Any, *, agent: Any = None
) -> httpx2.Auth | str | None:
    """What `user` connects to `connector` with: the store's credential, a pair's access token.

    It asks `store` under `credential_user(connector, user, agent=agent)`, `agent`
    being the principal of the named agent that acts, if any. A bearer string, an
    `httpx2.Auth` or `None` comes back as the store gave it. A
    [`TokenPair`][django_spec_agents.connectors.TokenPair] gives its `access_token`, first
    refreshed when it has a `refresh_token` and is within a minute of `expires_at`: its
    `refresh` runs on the connector's own guarded client (`connector_http_client` with the
    model's `url_policy`). The store is then asked once more. A pair with the same tokens is
    replaced through `store.save`; a credential saved meanwhile is kept and used; one revoked
    meanwhile stays gone, and the answer is `None`. When `refresh` raises, a credential saved
    meanwhile is used too; otherwise the error propagates, which leaves that connector out of
    a run. A change between that second look and `store.save` is still overwritten, since a
    `CredentialStore` has no compare-and-swap. The run's `auth` is
    [`connector_auth`][django_spec_agents.connectors.connector_auth]; a route that has a
    request and no run calls this with its user.
    """
    held = credential_user(connector, user, agent=agent)
    credential = await store.get(connector, held)
    if not isinstance(credential, TokenPair) or not _due(credential):
        return _sent(credential)
    tokens = _tokens(credential)
    async with connector_http_client(type(connector).url_policy()) as client:
        try:
            fresh = await credential.refresh(client)
        except Exception:
            current = await store.get(connector, held)
            if current is None or _tokens(current) == tokens:
                raise
            return _sent(current)
    current = await store.get(connector, held)
    if _tokens(current) != tokens:
        return _sent(current)
    await store.save(connector, held, fresh)
    return fresh.access_token


def _tokens(credential: Credential | None) -> tuple[str, str | None] | None:
    """What tells one pair from another: `refresh` may change the pair it is called on."""
    if not isinstance(credential, TokenPair):
        return None
    return credential.access_token, credential.refresh_token


def _sent(credential: Credential | None) -> httpx2.Auth | str | None:
    return credential.access_token if isinstance(credential, TokenPair) else credential


def _due(pair: TokenPair) -> bool:
    if pair.refresh_token is None or pair.expires_at is None:
        return False
    return pair.expires_at - _LEEWAY <= datetime.now(UTC)
