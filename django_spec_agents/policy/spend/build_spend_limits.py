from __future__ import annotations

from typing import Any

from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.tools import RunContext

from django_spec_agents.policy.spend.types.spend_budget import SpendBudget
from django_spec_agents.policy.spend.types.spend_limits_config import SpendLimitsConfig
from django_spec_agents.utils import is_standing_duty


def build_spend_limits(config: SpendLimitsConfig) -> AbstractCapability[Any]:
    """The ``SpendLimits`` ``config`` describes; needs ``[harness]``."""
    from pydantic_ai_harness.spend_limits import SpendLimits  # noqa: PLC0415 - the [harness] extra

    return SpendLimits(
        budgets=[_budget(budget) for budget in config.budgets],
        store=config.store,
        price=config.price,
    )


def _budget(budget: SpendBudget) -> Any:
    from pydantic_ai_harness.spend_limits import Budget  # noqa: PLC0415 - the [harness] extra

    return Budget(
        name=budget.name,
        usd=budget.usd,
        tokens=budget.tokens,
        window=budget.window,
        scope=_user_key if budget.per_user else None,
        warn_at=budget.warn_at,
    )


def _user_key(ctx: RunContext[Any]) -> str:
    chain: Any = getattr(ctx.deps, "chain", ())
    if is_standing_duty(chain):
        return f"agent:{chain[0][1]}"
    user: Any = getattr(ctx.deps, "user", None)
    if not getattr(user, "is_authenticated", False):
        return "anonymous"
    return f"user:{user.pk}"


__all__ = ["build_spend_limits"]
