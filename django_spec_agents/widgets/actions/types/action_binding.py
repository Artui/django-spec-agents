from __future__ import annotations

from dataclasses import field
from typing import Annotated, Any

from pydantic import Field, model_validator
from pydantic.dataclasses import dataclass

from django_spec_agents.widgets.recipe.types.recipe_config import RECIPE_CONFIG
from django_spec_agents.widgets.recipe.utils import pointer_tokens


@dataclass(frozen=True, kw_only=True, config=RECIPE_CONFIG)
class ActionBinding:
    """The tool one of a widget's buttons calls, and where its arguments come from.

    `toolset` is the leaf toolset's id. `fixed` holds arguments written when the widget was
    saved. `context` maps an argument to a JSON Pointer into what the click sends, such as
    `{"invoice": "/invoice"}`. Only top-level arguments are filled.
    """

    tool: Annotated[str, Field(min_length=1)]
    toolset: Annotated[str, Field(min_length=1)]
    fixed: dict[str, Any] = field(default_factory=dict)
    context: dict[str, str] = field(default_factory=dict)

    @model_validator(mode="after")
    def _each_argument_has_one_source(self) -> ActionBinding:
        if both := sorted(self.fixed.keys() & self.context.keys()):
            raise ValueError(f"arguments {both} are both fixed and from the context")
        if whole := [name for name, at in self.context.items() if not pointer_tokens(at)]:
            raise ValueError(f"arguments {whole} take the whole context")
        return self


__all__ = ["ActionBinding"]
