from __future__ import annotations

from pydantic_ai.exceptions import UsageLimitExceeded

WORK_BUDGET = "work_item"


def spent_work_budget(error: BaseException) -> bool:
    """Whether a run ended because its work item's budget was spent, not on another limit."""
    return isinstance(error, UsageLimitExceeded) and str(error).startswith(
        f"Budget {WORK_BUDGET!r} "
    )
