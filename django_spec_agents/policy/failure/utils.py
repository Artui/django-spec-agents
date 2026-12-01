from __future__ import annotations

from pydantic_ai.exceptions import ToolFailed


class PolicyToolFailed(ToolFailed):
    """The ``ToolFailed`` that ``ToolFailurePolicy`` raises in place of a tool's exception."""


_VOUCHED = "_django_spec_agents_about_the_caller"


def vouch_for_the_caller(error: BaseException) -> None:
    """Mark a denial its own spec raised before any row, so the policy may answer it."""
    setattr(error, _VOUCHED, True)


def is_vouched_for_the_caller(error: BaseException) -> bool:
    """Whether a ``SpecToolset`` vouched that ``error`` refused the caller, not a row."""
    return getattr(error, _VOUCHED, False) is True


__all__ = ["PolicyToolFailed", "is_vouched_for_the_caller", "vouch_for_the_caller"]
