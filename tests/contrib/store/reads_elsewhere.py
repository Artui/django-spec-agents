from __future__ import annotations

from typing import Any


class ReadsElsewhere:
    """A router whose reads go to a database that is not there, so one left to it raises."""

    def db_for_read(self, model: Any, **hints: Any) -> str:
        return "elsewhere"
