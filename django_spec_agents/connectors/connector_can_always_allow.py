from __future__ import annotations

from typing import Any

from django.http import HttpRequest

from django_spec_agents.connectors.abstract_connector import AbstractConnector
from django_spec_agents.connectors.types.approved_tool import ApprovedTool
from django_spec_agents.connectors.types.connector_policy import ConnectorPolicy
from django_spec_agents.connectors.utils import sync_answer


def connector_can_always_allow(
    policy: ConnectorPolicy[Any],
    request: HttpRequest,
    connector: AbstractConnector,
    tool: ApprovedTool,
) -> bool:
    """Whether `policy` lets the caller always allow `tool` of `connector`.

    Asks the policy's optional `can_always_allow_tool`, or `can_always_allow` by the tool's name
    where it has none. `tool` is the stored entry, or what `snapshot_tool` returns for a tool not
    approved yet. Ask `policy.can_write` first: this does not. It is sync and may query.
    `can_always_allow_tool` admits only by answering `True` itself, and an awaitable from either
    method admits nothing.
    """
    ask = getattr(policy, "can_always_allow_tool", None)
    if ask is None:
        return bool(sync_answer(policy.can_always_allow(request, connector, tool.name)))
    return sync_answer(ask(request, connector, tool)) is True
