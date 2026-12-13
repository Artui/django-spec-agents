from __future__ import annotations

import json
from dataclasses import replace
from typing import Any
from zoneinfo import ZoneInfo

from django_spec_agents.widgets.compiler.types.evidence import Evidence
from django_spec_agents.widgets.recipe.resolve_parameters import resolve_parameters
from django_spec_agents.widgets.recipe.types.parameter_kind import ParameterKind
from django_spec_agents.widgets.recipe.types.recipe import Recipe
from django_spec_agents.widgets.recipe.types.recipe_parameter import RecipeParameter

_ASK_CHARS = 2_000


def build_prompt(evidence: Evidence, data: Any, *, blank: Recipe) -> str:
    """What the model reads of one chat: the ask, the date it was, the calls and the data."""
    calls = "\n".join(
        _json(
            {
                "id": call.id,
                "tool": call.tool,
                "arguments": call.arguments,
                "result": evidence.results[call.id],
            }
        )
        for call in evidence.calls
    )
    return "\n\n".join(
        [
            f"The person asked:\n{evidence.ask[:_ASK_CHARS]}",
            _dates(evidence, blank),
            f"The calls, one a line:\n{calls}",
            f"The widget's data:\n{_json(data)}",
        ]
    )


def _dates(evidence: Evidence, blank: Recipe) -> str:
    """Every parameter's value in the chat, so that the model can tell which literal it was."""
    if evidence.rendered_at is None:
        return "The date of the chat is not known, so use no parameter."
    kinds = [kind for kind in ParameterKind if kind is not ParameterKind.DAYS_AGO]
    recipe = replace(blank, parameters={kind: RecipeParameter(kind=kind) for kind in kinds})
    values = resolve_parameters(recipe, at=evidence.rendered_at)
    weekday = evidence.rendered_at.astimezone(ZoneInfo(blank.timezone)).strftime("%A")
    listed = "\n".join(f"{kind} = {value}" for kind, value in values.items())
    return (
        f"Parameters had these values in the chat, a {weekday} in {blank.timezone}:\n{listed}\n"
        "days_ago = today less n days"
    )


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


__all__ = ["build_prompt"]
