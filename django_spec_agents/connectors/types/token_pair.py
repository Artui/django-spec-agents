from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

import httpx2


@dataclass(kw_only=True)
class TokenPair:
    """An access token with its refresh token and expiry, as a `CredentialStore` may return it.

    `expires_at` is timezone-aware; `None` never expires. Subclass it to carry what refreshing
    needs (the token endpoint, the client) and override `refresh`; the fields are keyword-only,
    so a subclass may add required ones. A run connects with `access_token` as a bearer token,
    and [`connector_credential`][django_spec_agents.connectors.connector_credential] calls
    `refresh` once the pair is within a minute of `expires_at` and it has a `refresh_token`.
    """

    access_token: str
    refresh_token: str | None = None
    expires_at: datetime | None = None

    async def refresh(self, client: httpx2.AsyncClient) -> TokenPair:
        """The new pair, requested through `client`, the connector's guarded client.

        Raise when the grant is refused. The default raises `NotImplementedError`: a pair that
        expires and holds a refresh token is a subclass that knows its token endpoint.
        """
        raise NotImplementedError(f"{type(self).__name__} does not implement refresh().")
