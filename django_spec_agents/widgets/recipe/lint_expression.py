from __future__ import annotations

from collections.abc import Collection

from django_spec_agents.widgets.recipe.check_expression import check_expression
from django_spec_agents.widgets.recipe.types.profile_issue import ProfileIssue


def lint_expression(expr: str, *, parameters: Collection[str] = ()) -> list[ProfileIssue]:
    """What profile 1 refuses in ``expr``; empty when a recipe may carry it.

    ``parameters`` are the recipe's names, the only ones `$params` may be read for.
    """
    return check_expression(expr, parameters).issues
