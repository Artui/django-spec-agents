from __future__ import annotations

from django_spec_agents.connectors.abstract_connector import AbstractConnector
from django_spec_agents.connectors.types.credential_store import CredentialStore


async def delete_connector(connector: AbstractConnector, store: CredentialStore) -> None:
    """Revoke every principal's credential for `connector` in `store`, then delete the row."""
    await store.revoke_all(connector)
    await connector.adelete()
