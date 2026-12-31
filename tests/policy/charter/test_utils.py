from __future__ import annotations

import pytest
from pydantic_ai.exceptions import UsageLimitExceeded

from django_spec_agents.policy.charter.utils import spent_work_budget


@pytest.mark.parametrize(
    ("error", "spent"),
    [
        (UsageLimitExceeded("Budget 'work_item' exhausted for this total: spent $5 of $4"), True),
        (UsageLimitExceeded("Budget 'named_agent' exhausted for this run: spent $5 of $4"), False),
        (ValueError("Budget 'work_item' exhausted for this total: spent $5 of $4"), False),
    ],
    ids=["the-works", "the-agents", "another-error"],
)
def test_only_the_works_own_budget_counts_as_spent(error: Exception, spent: bool) -> None:
    assert spent_work_budget(error) is spent
