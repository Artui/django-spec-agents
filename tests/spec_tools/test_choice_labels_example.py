from __future__ import annotations

import json
import pathlib
from typing import Any

from django.contrib.auth.models import AnonymousUser
from pydantic_ai import Agent
from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart, ToolCallPart, ToolReturnPart
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.tools import ToolDefinition
from pydantic_ai.toolsets import AbstractToolset

from django_spec_agents import AgentDeps
from tests.spec_tools.choice_labels_example import with_labels, without_labels

_QUICKSTART = pathlib.Path(__file__).resolve().parents[2] / "docs" / "spec-tools" / "quickstart.md"
_MARKER = "Return schema:\n\n"


async def _model_sees(toolset: AbstractToolset[Any]) -> tuple[dict[str, ToolDefinition], Any]:
    """The tool definitions the model is offered, and the result it gets for ``get_ticket``."""
    seen: dict[str, ToolDefinition] = {}
    results: list[Any] = []

    def model(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        seen.update({tool.name: tool for tool in info.function_tools})
        returned = [part for part in messages[-1].parts if isinstance(part, ToolReturnPart)]
        if not returned:
            return ModelResponse(parts=[ToolCallPart("get_ticket", {"pk": 7})])
        results.append(returned[0].content)
        return ModelResponse(parts=[TextPart("done")])

    agent = Agent(FunctionModel(model), toolsets=[toolset], deps_type=AgentDeps)
    await agent.run("Is ticket 7 closed?", deps=AgentDeps(user=AnonymousUser()))
    return seen, results[0]


def _status_in(description: str) -> dict[str, Any]:
    schema = json.loads(description.split(_MARKER, 1)[1])
    return schema["properties"]["status"]


def _shown(value: Any) -> str:
    return json.dumps(value, indent=2)


async def test_without_the_return_schemas_the_model_sees_the_value_alone():
    tools, result = await _model_sees(without_labels)

    assert result == {"id": 7, "status": 2}
    assert tools["get_ticket"].description == "Read a ticket."
    assert tools["get_ticket"].return_schema is None


async def test_with_the_return_schemas_the_model_is_told_each_value_s_label():
    tools, result = await _model_sees(with_labels)

    assert result == {"id": 7, "status": 2}
    description = tools["get_ticket"].description
    assert description is not None and description.startswith("Read a ticket.\n\n" + _MARKER)
    assert _status_in(description) == {
        "type": "integer",
        "oneOf": [{"const": 1, "title": "Open"}, {"const": 2, "title": "Closed"}],
    }


async def test_a_tool_taking_the_choice_shows_its_labels_without_the_return_schemas():
    tools, _ = await _model_sees(without_labels)

    assert tools["set_status"].parameters_json_schema["properties"]["status"] == {
        "type": "integer",
        "anyOf": [{"const": 1, "title": "Open"}, {"const": 2, "title": "Closed"}],
    }


async def test_the_quickstart_shows_what_the_model_is_given():
    page = _QUICKSTART.read_text()
    without, result = await _model_sees(without_labels)
    with_, _ = await _model_sees(with_labels)
    description = with_["get_ticket"].description
    assert description is not None

    assert '--8<-- "tests/spec_tools/choice_labels_example.py:spec"' in page
    assert _shown(result) in page
    assert _shown(_status_in(description)) in page
    assert _shown(without["set_status"].parameters_json_schema["properties"]["status"]) in page
