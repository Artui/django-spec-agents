from __future__ import annotations

from collections.abc import Iterable
from typing import Generic, Protocol

from django.http import HttpRequest

from django_spec_agents.connectors.types.connector_t import ConnectorT


class ConnectorPolicy(Protocol, Generic[ConnectorT]):
    """Who sees which connectors, who may write where, and who may always allow a tool."""

    def visible(self, request: HttpRequest) -> Iterable[ConnectorT]:
        """Every connector the caller may see, disabled ones too."""
        ...

    def can_write(self, request: HttpRequest, connector: ConnectorT) -> bool:
        """Whether the caller may save `connector`, a new unsaved one or an existing row."""
        ...

    def new_connector(self, request: HttpRequest) -> ConnectorT:
        """An unsaved connector carrying the scope (tenant, owner) the caller's create writes to."""
        ...

    def can_always_allow(self, request: HttpRequest, connector: ConnectorT, tool_name: str) -> bool:
        """Whether the caller may store "always allow" for `tool_name`; the default is ask."""
        ...
