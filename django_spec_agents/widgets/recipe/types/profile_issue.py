from __future__ import annotations

from dataclasses import dataclass

from django_spec_agents.widgets.recipe.types.profile_rule import ProfileRule


@dataclass(frozen=True)
class ProfileIssue:
    """One refusal of an expression: the rule, how to write it instead, and the offset."""

    rule: ProfileRule
    message: str
    position: int
