from __future__ import annotations

from typing import Any


class RunIdReusedError(ValueError):
    """Raised by a run store's ``claim`` for a run id its owner has claimed before.

    Run ids are single-use per owner: a resumed or retried run claims under a
    fresh id. Nothing was written; ``run_id`` names the refused id. A transport
    maps it to a client error rather than a server one.
    """

    def __init__(self, message: str, *, run_id: str) -> None:
        super().__init__(message)
        self.run_id = run_id

    def __reduce__(self) -> tuple[Any, ...]:
        """An exception is rebuilt from `args` alone, which `__init__` refuses."""
        return ValueError.__new__, (type(self), *self.args), self.__dict__


__all__ = ["RunIdReusedError"]
