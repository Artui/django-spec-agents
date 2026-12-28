from __future__ import annotations

import datetime
from typing import Any
from unittest import mock

import pytest
from django.utils import translation
from pydantic_ai.profiles.google import GoogleJsonSchemaTransformer, GoogleOpenAPISchemaTransformer
from pydantic_ai.profiles.openai import OpenAIJsonSchemaTransformer
from pydantic_ai.providers.anthropic import AnthropicJsonSchemaTransformer
from pydantic_ai.providers.openrouter import OpenRouterProvider
from pydantic_ai.tools import Tool
from pydantic_ai.toolsets.function import FunctionToolset

from django_spec_agents import build_toolset_catalog
from django_spec_agents.policy.guard.tool_guard import ToolGuard
from django_spec_agents.policy.guard.types.tool_guard_config import ToolGuardConfig
from django_spec_agents.registry.tool_registry import ToolRegistry
from django_spec_agents.routines import ROUTINE_AUTHORING_TOOLS, authoring_toolset
from tests.routines.testapp.models import OwnRoutinesPolicy

DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


def _routine_tools() -> FunctionToolset[Any]:
    guard = ToolGuard(ToolRegistry(), config=ToolGuardConfig())
    return authoring_toolset(OwnRoutinesPolicy(), mock.Mock(), agent_id="assistant", guard=guard)


def _by_name(toolset: FunctionToolset[Any]) -> dict[str, dict[str, Any]]:
    return {entry["name"]: entry for entry in build_toolset_catalog(toolset)}


def _weekday_items(schema: dict[str, Any]) -> dict[str, Any]:
    """The items of `weekdays`, wherever a transformer left the weekly branch."""
    branches = [*schema.get("$defs", {}).values()]
    branches += schema["properties"]["schedule"]["anyOf"]
    weekly = next(b for b in branches if "weekdays" in b.get("properties", {}))
    return weekly["properties"]["weekdays"]["items"]


def test_each_tool_of_the_toolset_has_the_entry_a_registry_tool_would() -> None:
    def close_books(until: datetime.date, quiet: bool) -> None:
        """Close the books."""

    def ping() -> None: ...

    assert build_toolset_catalog(FunctionToolset([Tool(close_books), Tool(ping)])) == [
        {
            "name": "close_books",
            "summary": "Close books",
            "description": "Close the books.",
            "arguments": {"until": {"format": "date"}},
        },
        {"name": "ping", "summary": "Ping"},
    ]


@pytest.mark.parametrize("name", ["create_routine", "update_routine"])
def test_a_routines_weekdays_carry_their_names_out_of_the_schedule(name: str) -> None:
    catalog = _by_name(_routine_tools())

    assert set(catalog) == ROUTINE_AUTHORING_TOOLS
    assert catalog[name]["arguments"]["schedule"] == {
        "properties": {
            "weekdays": {
                "items": {"oneOf": [{"const": n, "title": day} for n, day in enumerate(DAYS)]}
            }
        }
    }


def test_the_days_are_in_the_language_active_when_the_toolset_is_built() -> None:
    with translation.override("fr"):
        toolset = _routine_tools()

    schedule = _by_name(toolset)["create_routine"]["arguments"]["schedule"]
    assert schedule["properties"]["weekdays"]["items"]["oneOf"][0]["title"].lower() == "lundi"


@pytest.mark.parametrize("name", ["create_routine", "update_routine"])
@pytest.mark.parametrize("strict", [None, True])
@pytest.mark.parametrize(
    "transformer",
    [
        OpenAIJsonSchemaTransformer,
        AnthropicJsonSchemaTransformer,
        GoogleJsonSchemaTransformer,
        GoogleOpenAPISchemaTransformer,
        OpenRouterProvider.model_profile("google/gemini-2.5-flash")["json_schema_transformer"],
    ],
)
def test_each_providers_schema_still_says_a_weekday_is_one_of_seven(
    transformer: Any, strict: bool | None, name: str
) -> None:
    schema = _routine_tools().tools[name].tool_def.parameters_json_schema

    items = _weekday_items(transformer(schema, strict=strict).walk())

    assert "type" not in items
    options = items.get("oneOf") or items["anyOf"]
    assert len(options) == 7
    assert all("7" not in str(option) for option in options)
    if transformer is GoogleOpenAPISchemaTransformer:
        assert "oneOf" not in items
