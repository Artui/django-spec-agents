from __future__ import annotations

from typing import Any

from django_spec_agents.connectors.abstract_connector import AbstractConnector


def credential_user(connector: AbstractConnector, user: Any) -> Any:
    """Whom `connector`'s credential is kept under: `None` when it is shared, else `user`."""
    return None if connector.shared_credential else user
