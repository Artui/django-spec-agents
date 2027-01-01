from __future__ import annotations

from copy import copy
from typing import Any

from django.core.exceptions import ObjectDoesNotExist
from django.http import HttpRequest

from django_spec_agents.connectors.abstract_connector import AbstractConnector
from django_spec_agents.connectors.connector_unavailable_reason import (
    connector_unavailable_reason,
)
from django_spec_agents.connectors.types.connector_call_answer import ConnectorCallAnswer
from django_spec_agents.connectors.types.connector_policy import ConnectorPolicy
from django_spec_agents.connectors.utils import stored_tool_can_always_allow
from django_spec_agents.utils import (
    sync_answer,
    write_database,
)

_HIDDEN = "the user can no longer see it"
_REMOVED = "it was removed"
_OFF = "it was turned off"
_REFUSED = "the user may no longer use it"


def recheck_call(
    policy: ConnectorPolicy[Any], request: HttpRequest, connector: AbstractConnector, tool_name: str
) -> tuple[ConnectorCallAnswer, str]:
    """Reads the row again, since `policy.visible` may answer from rows read when the run began."""
    own = getattr(policy, "recheck_call", None)
    seen = connector if own is not None else _visible(policy, request, connector)
    if seen is None:
        return ConnectorCallAnswer.REFUSE, _HIDDEN
    row = _stored(seen)
    if row is None:
        return ConnectorCallAnswer.REFUSE, _REMOVED
    if not row.enabled:
        return ConnectorCallAnswer.REFUSE, _OFF
    if connector_unavailable_reason(policy, request, row) is not None:
        return ConnectorCallAnswer.REFUSE, _REFUSED
    always = tool_name in row.get_always_allowed_tools()
    if own is not None:
        answer = ConnectorCallAnswer(own(request, row, tool_name))
        if answer is ConnectorCallAnswer.REFUSE:
            return answer, _REFUSED
        always = always and answer is ConnectorCallAnswer.GO
    elif always:
        always = sync_answer(policy.can_write(request, row)) and stored_tool_can_always_allow(
            policy, request, row, tool_name
        )
    return (ConnectorCallAnswer.GO if always else ConnectorCallAnswer.ASK), ""


def _visible(
    policy: ConnectorPolicy[Any], request: HttpRequest, connector: AbstractConnector
) -> AbstractConnector | None:
    return next((row for row in policy.visible(request) if row.pk == connector.pk), None)


def _stored(row: AbstractConnector) -> AbstractConnector | None:
    """A copy as the row is stored now; it keeps what the policy annotated, and `row` is shared."""
    fresh = copy(row)
    try:
        fresh.refresh_from_db(using=write_database(row))
    except ObjectDoesNotExist:
        return None
    return fresh


__all__ = ["recheck_call"]
