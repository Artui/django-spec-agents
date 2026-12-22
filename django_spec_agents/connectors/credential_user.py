from __future__ import annotations

from typing import Any

from django_spec_agents.connectors.abstract_connector import AbstractConnector
from django_spec_agents.connectors.connector_not_connected_error import ConnectorNotConnectedError
from django_spec_agents.connectors.types.credential_holder import CredentialHolder


def credential_user(connector: AbstractConnector, user: Any, *, agent: Any = None) -> Any:
    """Whom `connector`'s credential is kept under, as its `credential_holder()` says.

    `None` when it is shared, else `user`. `agent` is the principal of the named agent the run
    acts as, `None` when there is none: a connector held by the agent answers with it. One held
    by the requester raises `ConnectorNotConnectedError` when an agent acts and `user` is no
    one, rather than connect as the agent.
    """
    holder = connector.credential_holder()
    if holder is CredentialHolder.SHARED:
        return None
    if agent is None:
        return user
    if holder is CredentialHolder.AGENT:
        return agent
    if user is None or not getattr(user, "is_authenticated", True):
        raise ConnectorNotConnectedError(connector)
    return user
