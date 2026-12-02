from __future__ import annotations

from typing import Any, Protocol

from django.db import models

from django_spec_agents.connectors.types.credential import Credential


class CredentialStore(Protocol):
    """Where a user's credential for a connector lives; the consumer's, never a default."""

    async def get(self, connector: models.Model, user: Any) -> Credential | None:
        """The credential to connect as `user`, refreshed if it needs to be; `None` sends none."""
        ...

    async def save(self, connector: models.Model, user: Any, credential: Credential) -> None:
        """Keep `credential` for `user` on `connector`, replacing any it held."""
        ...

    async def revoke(self, connector: models.Model, user: Any) -> None:
        """Forget `user`'s credential for `connector`, revoking it upstream where that applies."""
        ...

    async def revoke_all(self, connector: models.Model) -> None:
        """Forget every principal's credential for `connector`, as `delete_connector` asks."""
        ...
