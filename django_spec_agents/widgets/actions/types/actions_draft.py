from __future__ import annotations

from dataclasses import field
from typing import Annotated

from pydantic import Field
from pydantic.dataclasses import dataclass


@dataclass(frozen=True, kw_only=True)
class _Fixed:
    argument: Annotated[str, Field(description="The name of an argument of the tool.")]
    value: Annotated[str | int | float | bool | None, Field(description="Its value, always.")]


@dataclass(frozen=True, kw_only=True)
class _Taken:
    argument: Annotated[str, Field(description="The name of an argument of the tool.")]
    key: Annotated[str, Field(description="A key of the button's context.")]


@dataclass(frozen=True, kw_only=True)
class DraftedAction:
    """One button's proposal, not yet checked."""

    action: Annotated[str, Field(description="The name in the button's event.")]
    tool: Annotated[str, Field(description="The name of a listed tool.")]
    fixed: list[_Fixed] = field(default_factory=list)
    context: list[_Taken] = field(default_factory=list)


@dataclass(frozen=True, kw_only=True)
class ActionsDraft:
    """What the model writes; a button it leaves out stays unbound."""

    actions: list[DraftedAction]


__all__ = ["ActionsDraft", "DraftedAction"]
