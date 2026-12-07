from __future__ import annotations

from typing import Any


class ConnectorNotConnectedError(Exception):
    """The member has not connected a connector that needs their own credential."""

    def __init__(self, connector: Any) -> None:
        super().__init__(f"Connect {connector.name} first: no credential is stored for you.")
        self.connector = connector
