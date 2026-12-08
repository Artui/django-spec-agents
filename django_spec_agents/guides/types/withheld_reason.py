from __future__ import annotations

from enum import StrEnum


class WithheldReason(StrEnum):
    """Why a run does not offer a guide: the caller may not see it, a tool is missing, or the
    route does not match. A guide over the budget is offered in the catalog, so is not withheld."""

    NOT_VISIBLE = "not_visible"
    MISSING_TOOLS = "missing_tools"
    ROUTE = "route"


__all__ = ["WithheldReason"]
