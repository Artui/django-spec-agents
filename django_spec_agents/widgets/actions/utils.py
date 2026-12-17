from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Any

from pydantic import TypeAdapter
from pydantic_ai.tools import ToolDefinition

from django_spec_agents.widgets.actions.types.action_binding import ActionBinding
from django_spec_agents.widgets.recipe.same_value import same_value
from django_spec_agents.widgets.recipe.utils import find_pointer, pointer_tokens
from django_spec_agents.widgets.replay_tool_call import _Rules

_INTEGER = re.compile(r"-?[0-9]{1,15}")
_NUMBER = re.compile(r"-?[0-9]{1,15}(\.[0-9]{1,15})?")


class _Nothing(_Rules):
    """Allows no call, so that a replay under it only finds the tool."""

    def allow(self, tool_def: ToolDefinition) -> bool:
        return False


NOTHING_RUNS = _Nothing(consented=False, read_only_tools=frozenset(), guard=None)


def dump_binding(binding: ActionBinding) -> dict[str, Any]:
    """The binding as the JSON document to store."""
    return TypeAdapter(ActionBinding).dump_python(binding, mode="json", by_alias=True)


def parse_binding(document: Any) -> ActionBinding:
    """Read a stored binding, raising `ValueError` for one that breaks the rules."""
    return TypeAdapter(ActionBinding).validate_python(document)


def surface_components(operations: Iterable[dict[str, Any]]) -> list[Any]:
    """Every component the operations draw, and none of their data."""
    bodies = [
        operation.get(kind)
        for operation in operations
        for kind in ("createSurface", "updateComponents")
    ]
    return [
        component
        for body in bodies
        if isinstance(body, dict)
        for component in _list(body, "components")
    ]


def unsent_keys(binding: ActionBinding, contexts: Iterable[Mapping[str, Any]]) -> list[str]:
    """The context keys the binding reads that some component sending the action leaves out."""
    keys = dict.fromkeys(pointer_tokens(pointer)[0] for pointer in binding.context.values())
    held = list(contexts)
    return [key for key in keys if any(key not in context for context in held)]


def binding_fault(binding: ActionBinding, tool: ToolDefinition, *, shared: bool) -> str | None:
    """Why this binding cannot call the tool as it is now; it names arguments, never values."""
    schema = tool.parameters_json_schema
    known, required = schema.get("properties"), schema.get("required")
    if required is None:
        required = []
    if not isinstance(known, dict):
        known = {}
    if not isinstance(required, list):
        return "the tool's schema does not list what it requires"
    filled = [*binding.fixed, *binding.context]
    if unknown := [name for name in filled if name not in known]:
        return f"the tool has no argument {unknown}"
    if unfilled := [name for name in required if name not in filled]:
        return f"nothing fills the argument {unfilled}"
    if shared and (
        unlisted := [
            name
            for name, value in binding.fixed.items()
            if not _is_listed(value, _options(known[name], schema))
        ]
    ):
        return f"a shared widget fixes {unlisted} to a value the tool's schema does not list"
    return None


def typed_argument(value: Any, name: str, tool: ToolDefinition) -> Any:
    """`value`, or the number a text spells where the argument takes a number and no text."""
    schema = tool.parameters_json_schema
    types = {kind for option in _options(schema["properties"][name], schema) for kind in _t(option)}
    if not isinstance(value, str) or "string" in types:
        return value
    text = value.strip()
    if types & {"integer", "number"} and _INTEGER.fullmatch(text):
        return int(text)
    return float(text) if "number" in types and _NUMBER.fullmatch(text) else value


def _is_listed(value: Any, options: list[dict[str, Any]]) -> bool:
    """Whether the schema itself names the value: an enum, a constant, or true and false."""
    return any(
        any(same_value(value, one) for one in _list(option, "enum"))
        or ("const" in option and same_value(value, option["const"]))
        or (isinstance(value, bool) and "boolean" in _t(option))
        for option in options
    )


def _t(option: dict[str, Any]) -> list[str]:
    """The types a subschema names."""
    named = option.get("type")
    return (
        [named]
        if isinstance(named, str)
        else [t for t in _list(option, "type") if isinstance(t, str)]
    )


def _list(document: dict[str, Any], key: str) -> list[Any]:
    """The list at `key`, empty where a server or a model wrote something else."""
    value = document.get(key)
    return value if isinstance(value, list) else []


def _options(schema: Any, root: dict[str, Any]) -> list[dict[str, Any]]:
    """The schema and every alternative it offers, each `$ref` followed once."""
    options: list[dict[str, Any]] = []
    followed: set[str] = set()
    pending = [schema]
    while pending:
        option = pending.pop()
        if not isinstance(option, dict):
            continue
        options.append(option)
        for kind in ("anyOf", "oneOf", "allOf"):
            pending.extend(_list(option, kind))
        ref = option.get("$ref")
        if isinstance(ref, str) and ref.startswith("#/") and ref not in followed:
            followed.add(ref)
            try:
                container, key = find_pointer(root, ref[1:])
            except ValueError:
                continue
            pending.append(container[key])
    return options
