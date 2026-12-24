from __future__ import annotations

from typing import Any


class ConnectorNotConnectedError(Exception):
    """A connector has no credential to connect with: not connected yet, or ``reason``."""

    def __init__(self, connector: Any, reason: str | None = None) -> None:
        first = f"Connect {connector.name} first: no credential is stored for you."
        super().__init__(first if reason is None else f"{connector.name}: {reason}.")
        self.connector = connector

    def __reduce__(self) -> tuple[Any, ...]:
        """An exception is rebuilt from `args` alone, which `__init__` misreads."""
        return Exception.__new__, (type(self), *self.args), self.__dict__
