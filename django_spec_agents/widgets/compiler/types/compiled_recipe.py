from __future__ import annotations

from dataclasses import dataclass

from django_spec_agents.widgets.compiler.types.compile_status import CompileStatus
from django_spec_agents.widgets.recipe.types.recipe import Recipe


@dataclass(frozen=True, kw_only=True)
class CompiledRecipe:
    """What a compile gave: the recipe to store, why it ended, and what it cost.

    `drafts` counts the model's answers, a malformed one included. `model` is its name.
    """

    recipe: Recipe
    status: CompileStatus
    model: str
    drafts: int = 0
    input_tokens: int = 0
    output_tokens: int = 0

    @property
    def bound(self) -> list[str]:
        """The pointers a refresh fills, each proven against the saved data."""
        return list(self.recipe.paths)

    @property
    def frozen(self) -> list[str]:
        """The pointers that keep their saved value; `[""]` is the whole of the data."""
        return self.recipe.frozen

    @property
    def is_live(self) -> bool:
        """Whether a refresh changes anything. Say so to the person when it does not."""
        return bool(self.recipe.paths)
