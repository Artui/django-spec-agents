from __future__ import annotations

from typing import Any

from django.http import HttpRequest

from django_spec_agents.connectors.abstract_connector import AbstractConnector
from django_spec_agents.connectors.types.connector_policy import ConnectorPolicy


def connector_unavailable_reason(
    policy: ConnectorPolicy[Any], request: HttpRequest, connector: AbstractConnector
) -> str | None:
    """Why `policy` says `connector` may not be used, or `None` when it may.

    Asks the policy's optional `unavailable_reason`; one without it never objects. The text is the
    host's own, for a list of connectors to show as it is. Ask only about a connector
    `policy.visible` lists, so that no answer tells of one the caller cannot see. It is sync and
    may query.
    """
    ask = getattr(policy, "unavailable_reason", None)
    reason = None if ask is None else ask(request, connector)
    return None if reason is None else str(reason)
