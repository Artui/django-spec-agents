from __future__ import annotations

import json
import re
import weakref
from collections.abc import Mapping
from copy import deepcopy
from typing import Any

from django_spec_agents.registry.tool_registry import ToolRegistry
from django_spec_agents.types.agent_transport import AGENT_TRANSPORT
from django_spec_agents.types.x_hidden_key import X_HIDDEN_KEY

_MAX_LEVELS = 3
_MAX_LISTS = 3
_MAX_HOPS = 8
_MAX_UNIONS = 3

_RESULTS: dict[int, tuple[weakref.ref[Any], dict[str, Any] | None]] = {}


def build_tool_catalog(
    registry: ToolRegistry,
    *,
    mcp_server: Any = None,
    service_specs: dict[str, Any] | None = None,
    user: Any = None,
    request: Any = None,
) -> list[dict[str, Any]]:
    """The agent's server-tool catalog for the frontend to label tool-call cards.

    Server-side tools execute server-side, so their JSON Schema never reaches the
    browser and a web component cannot read an ``x-summary`` off it. This catalog
    is that channel: the component fetches it and maps tool name to label.

    Each entry is
    ``{"name", "summary", "summary_template"?, "description"?, "arguments"?, "result"?}``.
    ``summary`` is always present, resolved from ``@tool(summary=...)`` for
    registry tools and from ``display_name`` then ``title`` for an MCP server's,
    falling back to a prettified name. ``summary_template`` is a registry tool's
    ``@tool(summary_template=...)``, present only when set, and ``description`` is
    carried through when the source has one.

    ``arguments`` maps a top-level argument to what its input schema says about
    showing it, and nothing else: its ``title``, its ``format``, its choices as
    ``oneOf: [{"const", "title"?}]``, ``x-hidden: true``, the same for each of an
    object's fields under ``properties``, and for a list's elements under ``items``.
    Fields are read to three levels, the arguments being the first and a list
    staying at its own; a list is followed through three lists deep. The schema is the
    registry binding's ``input_schema``, the ``inputSchema`` an MCP server lists
    for its tool, or the kernel's ``spec_caller_input_schema`` for a service spec
    under the stamp the agent lists it with, so a FilterSet's ``filters_for_call``
    keeps here what each route's listing keeps.
    A union of objects is read as one object holding the fields of each: a field its
    branches describe differently is left out, and one that a single branch has is kept.
    A ``$ref`` and a nullable union are read through, and neither they nor
    ``$defs``, ``type`` or ``required`` are ever sent. A field's title is its own,
    never the one of the model it refers to. A title that only
    prettifies the key, as pydantic's are, is left out, and so are choices
    whose titles only repeat their values. Lazy strings are rendered in the
    language active now. An argument or a field with nothing to say is left out, and an
    entry with no such argument has no ``arguments`` key.

    ``result`` says what each field of a spec tool's result row is for, as
    ``{"rows"?: "items", "fields": {name: {"role", "kind"?}}}``: the kernel's
    ``output_field_roles``, read off the projection the payload goes through
    (an MCP tool's binding's). ``rows`` names the payload key holding a list's
    or a page's rows and is absent for a single row. A registry tool, and a
    spec with no field to describe, has no ``result`` key. A field keeps its
    ``kind`` on a call that sent ``raw_values``, where the value arrives without
    its formatting, so read the call's arguments before laying it out. It is for a display
    only: the schemas the model and an MCP client read are unchanged.

    ``result`` is worked out once per process, for as long as the spec (an MCP tool's
    binding) is alive: a serializer whose ``get_fields`` depends on settings, the database
    or the language keeps its first result until restart. The rest of an entry is built
    on every call.

    **An MCP server's tools are the ones its own listing shows ``user``**, with the
    arguments it shows them: its ``tool_gate``, ``FILTER_LISTINGS_BY_PERMISSIONS``
    and ``PER_CALLER_TOOL_SCHEMAS`` all apply. A tool that an ``affordances``
    condition makes unavailable right now is kept. The agent offers no other tool
    under a hidden tool's name, so a service spec sharing it is left out too.
    A server with none of the three lists the same tools for everyone, and needs
    no ``user``. Its checks may query, so call this off the event loop.

    **The catalog covers these sources and no others.** A tool attached through
    a transport's ``capabilities=`` / ``toolsets=`` is not listed and its card
    falls back to a prettified name — a degraded label, not a broken call.
    Enumerating those is not possible here: pydantic-ai exposes tool names only
    through ``AbstractToolset.get_tools``, which is async and needs a
    ``RunContext``, while this runs in a view with no run in sight.
    Route spec tools through a transport's ``service_specs=`` to keep labels.
    ``build_toolset_catalog`` gives the entries of a ``FunctionToolset`` you hold.

    Args:
        registry: The ``@tool`` registry, listed first; it wins name collisions.
        mcp_server: A django-spec-mcp ``MCPServer`` whose registered tools are
            appended.
        service_specs: A ``name -> spec`` mapping whose tools are appended, each
            described by the kernel's ``spec_description``, its service's or
            selector's docstring, for the person reading the tool card.
        user: Whose view of the MCP server's tools to show. For a visitor who is not
            logged in, pass an ``AnonymousUser``: ``None`` means nobody was named.
        request: The caller's request, which a gate or a check may read.

    Returns:
        One entry per tool, in that source order.

    Raises:
        ValueError: The server's listing depends on the caller, and no ``user`` was given.
        PermissionDenied: The server refuses ``user`` its listing, as it does an ``Impersonating``
            that ``SERVICE_SPECS_IMPERSONATION_POLICY`` does not allow.
    """
    catalog: list[dict[str, Any]] = []
    seen: set[str] = set()
    for binding in registry:
        spec = binding.spec
        entry = _entry(spec.name, spec.summary, spec.description, spec.summary_template)
        catalog.append(_with_arguments(entry, binding.input_schema))
        seen.add(spec.name)
    if mcp_server is not None:
        schemas = _listed_schemas(mcp_server, user, request)
        for binding in mcp_server.tools.all():
            if binding.name in seen:
                continue
            seen.add(binding.name)
            if binding.name not in schemas:
                continue
            summary = getattr(binding, "display_name", None) or getattr(binding, "title", None)
            description = getattr(binding, "display_description", None) or binding.description
            entry = _entry(binding.name, summary, description)
            entry = _with_arguments(entry, schemas[binding.name])
            catalog.append(_with_result(entry, binding, binding.spec, binding.audience_projection))
    if service_specs is not None:
        from django_service_specs import (  # noqa: PLC0415 - the [specs] extra
            build_call_context,
            kernel_spec,
            spec_caller_input_schema,
            spec_description,
        )

        for name, spec in service_specs.items():
            if name in seen:
                continue
            stamp = build_call_context(AGENT_TRANSPORT, action=name)
            schema = spec_caller_input_schema(spec, call_context=stamp)
            entry = _with_arguments(_entry(name, None, spec_description(spec)), schema)
            catalog.append(_with_result(entry, kernel_spec(spec), spec))
            seen.add(name)
    return catalog


def _listed_schemas(server: Any, user: Any, request: Any) -> dict[str, Mapping[str, Any]]:
    """The ``inputSchema`` of each tool the server lists for ``user``, by the tool's name."""
    from django.contrib.auth.models import (  # noqa: PLC0415 - needs the app registry
        AnonymousUser,
    )

    from django_spec_agents.integrations.utils import tool_pages  # noqa: PLC0415 - the [mcp] extra

    schemas: dict[str, Mapping[str, Any]] = {}
    caller = AnonymousUser() if user is None else user
    for page in tool_pages(server, user=caller, request=request):
        if user is None and page["cacheScope"] != "public":
            raise ValueError(
                "This MCP server lists its tools per caller (tool_gate, "
                "FILTER_LISTINGS_BY_PERMISSIONS or PER_CALLER_TOOL_SCHEMAS): pass user= to "
                "build_tool_catalog, an AnonymousUser for a visitor who is not logged in."
            )
        schemas.update({tool["name"]: tool["inputSchema"] for tool in page["tools"]})
    return schemas


def _entry(
    name: str, summary: str | None, description: str | None, template: str | None = None
) -> dict[str, Any]:
    entry: dict[str, Any] = {"name": name, "summary": summary or _prettify(name)}
    if template is not None:
        entry["summary_template"] = template
    if description:
        entry["description"] = description
    return entry


def _with_arguments(entry: dict[str, Any], schema: Mapping[str, Any]) -> dict[str, Any]:
    arguments = _project_fields(schema, schema.get("$defs", {}), 1)
    if arguments:
        entry["arguments"] = arguments
    return entry


def _with_result(
    entry: dict[str, Any], declaration: Any, spec: Any, projection: Any = None
) -> dict[str, Any]:
    """Adds a copy of ``result``, kept by identity for as long as ``declaration`` lives."""
    key = id(declaration)
    held = _RESULTS.get(key)
    if held is None:
        alive = weakref.ref(declaration, lambda _dead: _RESULTS.pop(key, None))
        held = _RESULTS.setdefault(key, (alive, _result(spec, projection)))
    if held[1] is not None:
        entry["result"] = deepcopy(held[1])
    return entry


def _result(spec: Any, projection: Any) -> dict[str, Any] | None:
    """The roles of a row's fields, under the payload key holding the rows when it is a list."""
    from django_service_specs import (  # noqa: PLC0415 - the [specs] extra
        output_field_roles,
        spec_output_schema,
    )

    fields = output_field_roles(spec, projection=projection)
    if not fields:
        return None
    many = (spec_output_schema(spec) or {}).get("type") in ("array", ["array", "null"])
    return {"rows": "items", "fields": fields} if many else {"fields": fields}


def _project_fields(
    schema: Mapping[str, Any], defs: Mapping[str, Any], level: int
) -> dict[str, Any]:
    """The projection of each property that has one; an object's fields are one level deeper."""
    return {key: node for key, node in _describe_fields(schema, defs, level).items() if node}


def _describe_fields(
    schema: Mapping[str, Any], defs: Mapping[str, Any], level: int, unions: int = 0
) -> dict[str, Any]:
    """Each property's projection, empty where a union's branches differ on it or none speaks."""
    if level > _MAX_LEVELS or unions > _MAX_UNIONS:
        return {}
    merged: dict[str, Any] = {}
    for branch in (*schema.get("anyOf", ()), *schema.get("oneOf", ())):
        fields = _describe_fields(_value_schema(branch, defs), defs, level, unions + 1)
        for key, node in fields.items():
            merged[key] = node if merged.get(key, node) == node else {}
    own = {
        key: _project(
            prop, defs, level, auto_titles=(_prettify(key), key.replace("_", " ").title())
        )
        for key, prop in schema.get("properties", {}).items()
    }
    return merged | {key: node for key, node in own.items() if node or key not in merged}


def _project(
    prop: Any,
    defs: Mapping[str, Any],
    level: int,
    *,
    lists: int = 0,
    auto_titles: tuple[str, ...] = (),
) -> dict[str, Any]:
    """What a node says about its display; a lazy string resolves in the active locale."""
    if not isinstance(prop, Mapping):
        return {}
    projected: dict[str, Any] = {}
    title = prop.get("title")
    if title is not None and str(title) not in auto_titles:
        projected["title"] = str(title)
    value = _value_schema(prop, defs)
    if "format" in value:
        projected["format"] = str(value["format"])
    labels = _labels(value)
    if labels:
        projected["oneOf"] = labels
    if prop.get(X_HIDDEN_KEY):
        projected[X_HIDDEN_KEY] = True
    fields = _project_fields(value, defs, level + 1)
    if fields:
        projected["properties"] = fields
    if lists < _MAX_LISTS:
        items = _project(value.get("items"), defs, level, lists=lists + 1)
        if items:
            projected["items"] = items
    return projected


def _value_schema(prop: Mapping[str, Any], defs: Mapping[str, Any]) -> Mapping[str, Any]:
    """The schema behind each ``$ref`` and nullable union, or none past ``_MAX_HOPS`` of them."""
    for _ in range(_MAX_HOPS):
        if not isinstance(prop, Mapping):
            return {}
        branches = [branch for branch in prop.get("anyOf", ()) if branch != {"type": "null"}]
        if "$ref" in prop:
            prop = defs.get(prop["$ref"].rpartition("/")[2], {})
        elif len(branches) == 1 and not _is_choice(branches[0]):
            prop = branches[0]
        else:
            return prop
    return {}


def _labels(value: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The ``{const, title}`` choices, empty unless some title says more than its value."""
    choices: list[dict[str, Any]] = []
    for option in value.get("oneOf") or value.get("anyOf") or ():
        if not isinstance(option, Mapping):
            continue
        if "const" in option:
            choice = {"const": option["const"]}
        elif option.get("type") == "null":
            choice = {"const": None}
        else:
            continue
        if "title" in option:
            choice["title"] = str(option["title"])
        choices.append(choice)
    if not any(_names_more(choice) for choice in choices):
        return []
    return choices


def _is_choice(branch: Any) -> bool:
    return isinstance(branch, Mapping) and "const" in branch


def _names_more(choice: Mapping[str, Any]) -> bool:
    const = choice["const"]
    return choice.get("title", str(const)) not in (str(const), json.dumps(const))


def _prettify(name: str) -> str:
    """Fallback label from a tool name: ``query_model`` → ``"Query model"``."""
    text = " ".join(word for word in re.split(r"[_\-\s]+", name) if word)
    return text[:1].upper() + text[1:]


__all__ = ["build_tool_catalog"]
