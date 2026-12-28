from __future__ import annotations

ROUTINE_REFUSAL_CODES: frozenset[str] = frozenset(
    {
        "agent_required",
        "agent_too_long",
        "interval_out_of_range",
        "name_required",
        "name_too_long",
        "prompt_required",
        "prompt_too_long",
        "schedule_malformed",
        "time_malformed",
        "time_not_local_minute",
        "timezone_unknown",
        "too_many_routines",
        "tool_not_grantable",
        "tool_unknown",
        "weekday_out_of_range",
        "weekday_required",
        "weekdays_malformed",
    }
)
"""Every `code` this package gives an `InvalidRoutineError`. A later release may add one."""

__all__ = ["ROUTINE_REFUSAL_CODES"]
