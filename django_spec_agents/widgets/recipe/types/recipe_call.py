from __future__ import annotations

from dataclasses import field
from typing import Annotated, Any, Literal

from pydantic import Field
from pydantic.dataclasses import dataclass

from django_spec_agents.widgets.recipe.types.recipe_config import RECIPE_CONFIG


@dataclass(frozen=True, kw_only=True, config=RECIPE_CONFIG)
class RecipeCall:
    """One tool call a refresh replays.

    `toolset` is the leaf toolset's id, and `side` says who runs the call: the server, or
    the browser, which posts the result back. `argument_parameters` maps a JSON pointer
    into `arguments` to the parameter whose value replaces the literal there.
    """

    id: Annotated[str, Field(pattern=r"^[A-Za-z][A-Za-z0-9_]{0,63}$")]
    tool: Annotated[str, Field(min_length=1)]
    toolset: str | None = None
    side: Literal["server", "client"]
    arguments: dict[str, Any] = field(default_factory=dict)
    argument_parameters: dict[str, str] = field(default_factory=dict)
