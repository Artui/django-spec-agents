from __future__ import annotations

from collections.abc import Iterable
from typing import Generic, Protocol

from django.http import HttpRequest

from django_spec_agents.connectors.types.connector_t import ConnectorT


class ConnectorPolicy(Protocol, Generic[ConnectorT]):
    """Who sees which connectors, who may write where, and who may always allow a tool.

    Before each call a run asks `visible` again, then `can_write` and `can_always_allow` where
    the tool is always allowed. A policy may define one more method, which is then asked in place
    of those three: `recheck_call(request, connector, tool_name)`, returning a
    [`ConnectorCallAnswer`][django_spec_agents.connectors.ConnectorCallAnswer]. `connector` is
    the row as stored now, and `tool_name` the server's own name for the tool. It is sync and may
    query. One that raises, or answers anything else, refuses the call.
    """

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
        """Whether a caller `can_write` admits may store and have honoured "always allow"."""
        ...
