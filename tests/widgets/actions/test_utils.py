from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError
from pydantic_ai.tools import ToolDefinition

from django_spec_agents.widgets.actions.surface_actions import surface_actions
from django_spec_agents.widgets.actions.types.action_binding import ActionBinding
from django_spec_agents.widgets.actions.utils import (
    binding_fault,
    dump_binding,
    parse_binding,
    typed_argument,
    unsent_keys,
)
from tests.widgets.actions.utils import PAY, button, surface


def _tool(schema: Any, **root: Any) -> ToolDefinition:
    properties = {"properties": {"value": schema}}
    return ToolDefinition(
        name="tool", parameters_json_schema={"type": "object", **properties, **root}
    )


def test_a_binding_is_stored_by_name_and_read_back() -> None:
    document = dump_binding(PAY)

    assert document == {
        "tool": "set_status",
        "toolset": "tools",
        "fixed": {"status": "paid"},
        "context": {"invoice": "/invoice"},
    }
    assert parse_binding(document) == PAY


@pytest.mark.parametrize(
    "broken",
    [
        {"tool": ""},
        {"toolset": ""},
        {"toolset": None},
        {"consent": "never"},
        {"fixed": {"invoice": 7}},
        {"context": {"invoice": "invoice"}},
        {"context": {"invoice": ""}},
        {"context": {"invoice": "/"}},
    ],
)
def test_a_binding_that_breaks_a_rule_is_not_read(broken: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        parse_binding({**dump_binding(PAY), **broken})


@pytest.mark.parametrize(
    ("schema", "value", "listed"),
    [
        ({"enum": ["paid", "late"]}, "paid", True),
        ({"enum": ["paid", "late"]}, "open", False),
        ({"enum": [1]}, True, False),
        ({"const": "paid"}, "paid", True),
        ({"const": "paid"}, "late", False),
        ({"type": "boolean"}, False, True),
        ({"type": ["boolean", "null"]}, True, True),
        ({"type": "boolean"}, "true", False),
        ({"type": "string", "default": "paid"}, "paid", False),
        ({"type": "integer"}, 7, False),
        ({"anyOf": [{"enum": ["paid"]}, {"type": "null"}]}, "paid", True),
        ({"oneOf": [{"type": "null"}, {"const": "paid"}]}, "paid", True),
        ({"allOf": [{"$ref": "#/$defs/Status"}]}, "paid", True),
        ({"$ref": "#/$defs/Status"}, "late", False),
        ({"$ref": "#/$defs/Loop"}, "paid", False),
        ({"$ref": "#/$defs/Gone"}, "paid", False),
        ({"$ref": "https://example.test/status"}, "paid", False),
        ({"not": {"enum": ["paid"]}}, "paid", False),
        (True, "paid", False),
        ({"type": "string"}, None, False),
    ],
)
def test_a_shared_widget_fixes_only_what_the_schema_lists(
    schema: Any, value: Any, listed: bool
) -> None:
    loop = {"anyOf": [{"$ref": "#/$defs/Loop"}]}
    tool = _tool(schema, **{"$defs": {"Status": {"enum": ["paid"]}, "Loop": loop}})
    binding = ActionBinding(tool="tool", toolset="tools", fixed={"value": value})

    assert (binding_fault(binding, tool, shared=True) is None) is listed
    assert binding_fault(binding, tool, shared=False) is None


def test_a_tool_whose_schema_names_nothing_takes_no_argument() -> None:
    bare = ToolDefinition(name="tool", parameters_json_schema={"type": "object"})

    assert binding_fault(ActionBinding(tool="t", toolset="s"), bare, shared=True) is None
    assert binding_fault(PAY, bare, shared=False) is not None


@pytest.mark.parametrize(
    ("schema", "sent", "taken"),
    [
        ({"type": "integer"}, "-12", -12),
        ({"type": "integer"}, "1.5", "1.5"),
        ({"type": "integer"}, "1_000", "1_000"),
        ({"type": "integer"}, "9" * 16, "9" * 16),
        ({"type": "integer"}, "٧", "٧"),
        ({"type": "integer"}, "", ""),
        ({"type": "integer"}, 7, 7),
        ({"type": "number"}, "1.5", 1.5),
        ({"type": "number"}, "2", 2),
        ({"type": "number"}, "nan", "nan"),
        ({"type": "number"}, "1e9", "1e9"),
        ({"anyOf": [{"type": "integer"}, {"type": "null"}]}, "7", 7),
        ({"anyOf": [{"type": "integer"}, {"type": "string"}]}, "7", "7"),
        ({"type": "string"}, "007", "007"),
        ({"type": "boolean"}, "1", "1"),
    ],
)
def test_a_text_becomes_a_number_only_where_no_text_is_taken(
    schema: Any, sent: Any, taken: Any
) -> None:
    value = typed_argument(sent, "value", _tool(schema))

    assert (value, type(value)) == (taken, type(taken))


def test_a_surfaces_actions_are_found_wherever_a_component_holds_one() -> None:
    menu = {"id": "menu", "items": [{"action": {"event": {"name": "archive", "context": {}}}}]}
    local = {"id": "open", "action": {"functionCall": {"call": "openUrl", "args": {}}}}
    nameless = {"id": "odd", "action": {"event": {"name": 3}}}
    operations = surface(
        button(context={"invoice": {"@path": "id"}, "event": {"name": "inside"}}),
        menu,
        local,
        nameless,
        button(context=None),
        data={"event": {"name": "from_the_data"}},
    )
    created = {"surfaceId": "invoices", "components": [button("first")]}
    created["dataModel"] = {"event": {"name": "from_the_data"}}

    found = surface_actions([{"createSurface": created}, *operations])

    assert list(found) == ["first", "mark_paid", "archive"]
    assert found["mark_paid"] == [{"invoice": {"@path": "id"}, "event": {"name": "inside"}}, {}]


def test_a_key_counts_only_where_every_sender_has_it() -> None:
    nested = ActionBinding(tool="t", toolset="s", context={"a": "/row/id", "b": "/x~1y"})

    assert unsent_keys(nested, [{"row": 1, "x/y": 2}]) == []
    assert unsent_keys(nested, [{"row": 1, "x/y": 2}, {"row": 1}]) == ["x/y"]
