from __future__ import annotations

from dataclasses import dataclass

from django_spec_agents.widgets.recipe.types.path_outcome import PathOutcome


@dataclass(frozen=True, kw_only=True)
class ShapeIssue:
    """A path that lost its shape: `variant` says on which results, `outcome` what it gave.

    The variants are `no rows`, `row N alone` (from 1) and `rows doubled`.
    """

    variant: str
    outcome: PathOutcome

    @property
    def message(self) -> str:
        """The issue in one line for the recipe's writer. It quotes the answer, so it holds data."""
        if self.outcome.error is not None:
            return f"With {self.variant} it gives no answer: {self.outcome.error}"[:300]
        answer = f"With {self.variant} its lists, objects or keys differ: {self.outcome.value!r}"
        return answer[:300]
