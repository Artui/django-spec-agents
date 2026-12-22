from __future__ import annotations

from typing import Any, Protocol

from django.db import models

from django_spec_agents.connectors.types.credential import Credential


class CredentialStore(Protocol):
    """Where a credential for a connector lives; the consumer's, never a default.

    `user` is `None` for a connector's shared credential, and a named agent's principal for one
    the agent holds (`credential_user` decides). Key rows on the model and the pk together,
    `f"{user._meta.label}:{user.pk}"`: an agent's principal and a user can have the same pk, so
    a bare pk hands one the other's credential, and a refresh overwrites it.
    """

    async def get(self, connector: models.Model, user: Any) -> Credential | None:
        """The credential to connect as `user`; `None` sends none, a `TokenPair` is refreshed."""
        ...

    async def save(self, connector: models.Model, user: Any, credential: Credential) -> None:
        """Keep `credential` for `user` on `connector`, replacing any it held."""
        ...

    async def revoke(self, connector: models.Model, user: Any) -> None:
        """Forget `user`'s credential for `connector`, revoking it upstream where that applies."""
        ...

    async def revoke_all(self, connector: models.Model) -> None:
        """Forget every credential for `connector`, the shared one too; `delete_connector` asks."""
        ...
