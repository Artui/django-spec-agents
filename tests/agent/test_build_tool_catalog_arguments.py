from __future__ import annotations

import datetime
import enum
import json
from types import SimpleNamespace
from typing import Annotated, Any, Literal
from unittest import mock

import django_filters
import pytest
from django import forms
from django.contrib.auth.models import AnonymousUser, User
from django.db import models
from django.utils.functional import lazy
from django_service_specs import (
    DEFAULT_POOL_SEEDS,
    FormValidator,
    Parameter,
    Parameters,
    SelectorKind,
    SelectorSpec,
    ServerArguments,
    ServiceSpec,
    Unrestricted,
    call_transport,
)
from django_spec_mcp import MCPServer
from pydantic import BaseModel, ConfigDict, Field, RootModel, WithJsonSchema
from typing_extensions import TypeAliasType

from django_spec_agents import SchemaStrategy, ToolRegistry, tool
from django_spec_agents.agent.build_tool_catalog import build_tool_catalog
from django_spec_agents.spec_tools import SpecToolset
from tests.spec_tools.test_spec_toolset import ctx_for
from tests.spec_tools.testapp.models import Widget

_WORDING = ["Open"]
_open_label = lazy(lambda: _WORDING[0], str)()
_note_title = lazy(lambda: "Note text", str)()


class Status(models.TextChoices):
    OPEN = "open", _open_label
    DONE = "done", "Done"


class Priority(enum.Enum):
    LOW = "low"
    HIGH = "high"

    @classmethod
    def __get_pydantic_json_schema__(cls, core_schema: Any, handler: Any) -> Any:
        """Titles each member in the ``$defs`` entry a property reaches by ``$ref``."""
        schema = handler(core_schema)
        handler.resolve_ref_schema(schema)["oneOf"] = [
            {"const": member.value, "title": member.name.title()} for member in cls
        ]
        return schema


def _ticket(
    due_date: datetime.date,
    status: Status,
    mode: Literal["fast", "slow"] = "fast",
    note: Annotated[str, Field(title=_note_title, json_schema_extra={"x-hidden": True})] = "",
    maybe: Status | None = None,
    when: datetime.date | None = None,
    query: str = "",
) -> None:
    """File a ticket."""


def _registry(strategy: SchemaStrategy) -> ToolRegistry:
    reg = ToolRegistry()
    tool(reg, name="ticket", schema_strategy=strategy)(_ticket)
    return reg


def _arguments(catalog: list[dict[str, Any]], name: str) -> Any:
    return next(entry for entry in catalog if entry["name"] == name).get("arguments")


_STATUS_LABELS = [{"const": "open", "title": "Open"}, {"const": "done", "title": "Done"}]


def test_a_hand_built_tool_projects_titles_formats_labels_and_hidden() -> None:
    assert _arguments(build_tool_catalog(_registry(SchemaStrategy.HAND_BUILT)), "ticket") == {
        "due_date": {"format": "date"},
        "status": {"oneOf": _STATUS_LABELS},
        "note": {"title": "Note text", "x-hidden": True},
        "maybe": {"oneOf": _STATUS_LABELS},
        "when": {"format": "date"},
    }


def test_a_pydantic_tool_drops_auto_titles_and_reads_through_refs_and_unions() -> None:
    reg = _registry(SchemaStrategy.PYDANTIC)

    @tool(reg, schema_strategy=SchemaStrategy.PYDANTIC)
    def triage(priority: Priority, fallback: Priority | None = None, either: int | str = 0) -> None:
        """Triage."""

    catalog = build_tool_catalog(reg)

    # Pydantic labels no enum of its own: ``status`` and ``maybe`` carry nothing.
    assert _arguments(catalog, "ticket") == {
        "due_date": {"format": "date"},
        "note": {"title": "Note text", "x-hidden": True},
        "when": {"format": "date"},
    }
    labels = [{"const": "low", "title": "Low"}, {"const": "high", "title": "High"}]
    assert _arguments(catalog, "triage") == {
        "priority": {"oneOf": labels},
        "fallback": {"oneOf": labels},
    }


def test_a_union_of_two_non_null_branches_projects_neither() -> None:
    reg = ToolRegistry()

    @tool(reg, schema_strategy=SchemaStrategy.PYDANTIC)
    def schedule(at: datetime.date | int | None = None) -> None:
        """Schedule."""

    assert _arguments(build_tool_catalog(reg), "schedule") is None


def _projected(properties: dict[str, Any], defs: dict[str, Any] | None = None) -> Any:
    """What the catalog says of a tool whose input schema is written out by hand."""
    reg = ToolRegistry()
    tool(reg, name="raw")(lambda: None)
    binding = next(iter(reg))
    schema = {"type": "object", "properties": properties, "$defs": defs or {}}
    listed = mock.MagicMock()
    listed.__iter__.return_value = [
        SimpleNamespace(spec=binding.spec, input_schema=schema),
    ]
    return _arguments(build_tool_catalog(listed), "raw")


def _object(**properties: Any) -> dict[str, Any]:
    return {"type": "object", "properties": properties}


@pytest.mark.parametrize("union", ["anyOf", "oneOf"])
def test_a_union_of_objects_projects_the_fields_of_each(union: str) -> None:
    day = {"type": "string", "format": "date"}
    defs = {"Once": _object(kind={"const": "once"}, on=day)}
    every = _object(kind={"const": "every"}, hours={"type": "integer", "title": "Every N hours"})
    when = {union: [{"$ref": "#/$defs/Once"}, every, {"type": "null"}, {"type": "string"}]}

    assert _projected({"when": when}, defs) == {
        "when": {"properties": {"on": {"format": "date"}, "hours": {"title": "Every N hours"}}}
    }


@pytest.mark.parametrize(
    "others",
    [
        [{"type": "string", "title": "Second"}],
        [{"type": "string"}],
        [{"type": "string"}, {"type": "string", "title": "First"}],
        [{"type": "string", "title": "Second"}, {"type": "string", "title": "First"}],
    ],
    ids=["differs", "silent", "silent-then-same", "differs-then-same"],
)
def test_a_field_the_branches_of_a_union_disagree_on_is_left_out(others: list[Any]) -> None:
    first = {"type": "string", "title": "First"}
    same = {"type": "string", "title": "Shared"}
    branches = [_object(same=same, note=note) for note in [first, *others]]

    assert _projected({"when": {"anyOf": branches}}) == {
        "when": {"properties": {"same": {"title": "Shared"}}}
    }


def test_a_field_beside_a_union_keeps_what_it_says_itself() -> None:
    held = _object(note={"title": "Own"}, plain={"type": "string"})
    held["anyOf"] = [_object(note={"title": "Branch"}, plain={"title": "Told"}), {"required": []}]

    assert _projected({"when": held}) == {
        "when": {"properties": {"note": {"title": "Own"}, "plain": {"title": "Told"}}}
    }


def test_a_union_inside_a_union_is_merged_and_one_of_itself_ends() -> None:
    inner = {"anyOf": [_object(b={"title": "Bee"}), _object(c={"title": "Sea"})]}
    looped = {"anyOf": [{"$ref": "#/$defs/Loop"}, _object(a={"title": "Ay"}), inner]}

    assert _projected({"when": {"$ref": "#/$defs/Loop"}}, {"Loop": looped}) == {
        "when": {"properties": {"a": {"title": "Ay"}, "b": {"title": "Bee"}, "c": {"title": "Sea"}}}
    }


class _TicketForm(forms.Form):
    status = forms.ChoiceField(choices=[("open", "Open"), ("done", "Done")])
    stage = forms.ChoiceField(choices=[("", "Unset"), ("a", "A")], required=False)
    due = forms.DateField(required=False)
    count = forms.IntegerField(label="How many")
    secret = forms.DateField(required=False)


def _file(*, data: Any, user: Any = None) -> dict[str, Any]:
    return {}


def _form_spec() -> ServiceSpec:
    return ServiceSpec(
        service=_file,
        validator=FormValidator(_TicketForm),
        permissions=[Unrestricted()],
        atomic=False,
    )


# The kernel states a choice's label and a format, and no property title or hidden flag.
_KERNEL_ARGUMENTS = {
    "status": {"oneOf": _STATUS_LABELS},
    "stage": {"oneOf": [{"const": "a", "title": "A"}, {"const": None}]},
    "due": {"format": "date"},
}


def _rows(*, tenant: Any = None, since: Any = None) -> list[Any]:
    return []


def _seeded_spec() -> SelectorSpec:
    reads = Parameters.of(
        Parameter("tenant", "string", format="date", reflected=True),
        Parameter("since", "string", format="date"),
    )
    return SelectorSpec(
        kind=SelectorKind.RETRIEVE, selector=_rows, reads=reads, permissions=[Unrestricted()]
    )


def test_an_mcp_tool_projects_the_kernel_schema_it_advertises() -> None:
    seeds = DEFAULT_POOL_SEEDS.extend(tenant=lambda *, user: None)
    server = MCPServer(name="catalog-arguments", pool_seeds=seeds)
    server.register_tool(
        _form_spec(),
        name="file_ticket",
        description="File it.",
        server_arguments=ServerArguments(withheld=frozenset({"secret"})),
    )
    server.register_tool(_seeded_spec(), name="recent", description="Recent rows.")

    catalog = build_tool_catalog(ToolRegistry(), mcp_server=server)

    # ``secret`` and the seeded ``tenant`` are the server's to fill, so they are never shown.
    assert _arguments(catalog, "file_ticket") == _KERNEL_ARGUMENTS
    assert _arguments(catalog, "recent") == {"since": {"format": "date"}}


def test_a_service_spec_projects_the_kernel_schema() -> None:
    catalog = build_tool_catalog(ToolRegistry(), service_specs={"file_ticket": _form_spec()})

    assert _arguments(catalog, "file_ticket") == {
        **_KERNEL_ARGUMENTS,
        "secret": {"format": "date"},
    }


def _list_open(user: Any = None) -> list[Any]:
    return []


def test_a_tool_with_nothing_to_project_has_no_arguments_key() -> None:
    reg = ToolRegistry()

    @tool(reg)
    def search(
        query: str, mode: Literal["fast", "slow"] = "fast", strict: Literal[True, False] = True
    ) -> None:
        """Search."""

    specs = {
        "listing": SelectorSpec(
            kind=SelectorKind.LIST, selector=_list_open, permissions=[Unrestricted()]
        )
    }

    catalog = build_tool_catalog(reg, service_specs=specs)

    assert json.dumps(catalog) == json.dumps(
        [
            {"name": "search", "summary": "Search", "description": "Search."},
            {"name": "listing", "summary": "Listing"},
        ]
    )


def test_lazy_labels_resolve_at_each_build() -> None:
    reg = _registry(SchemaStrategy.HAND_BUILT)

    first = build_tool_catalog(reg)
    _WORDING[0] = "Ouvert"
    try:
        second = build_tool_catalog(reg)
    finally:
        _WORDING[0] = "Open"

    assert _arguments(first, "ticket")["status"]["oneOf"][0] == {"const": "open", "title": "Open"}
    title = _arguments(second, "ticket")["status"]["oneOf"][0]["title"]
    assert (title, type(title)) == ("Ouvert", str)
    json.dumps(second)


class _Address(BaseModel):
    street: Annotated[str, Field(title="Street and number", description="As on the bill.")]
    since: datetime.date | None = None
    token: Annotated[str, Field(json_schema_extra={"x-hidden": True})] = ""


class _Company(BaseModel):
    name: str
    priority: Priority
    office: Annotated[_Address, Field(title="Head office")]


class _Person(BaseModel):
    born: datetime.date
    parent: _Person | None = None
    children: list[_Person] = []


def _nested_registry() -> ToolRegistry:
    reg = ToolRegistry()

    @tool(reg, schema_strategy=SchemaStrategy.PYDANTIC)
    def onboard(
        billing: _Address,
        companies: list[_Company],
        shipping: _Address | None = None,
        former: list[_Address] | None = None,
        by_city: dict[str, _Address] = {},  # noqa: B006
        pair: tuple[int, _Address] | None = None,
        tags: list[str] = [],  # noqa: B006
        empty: dict[str, Any] = {},  # noqa: B006
    ) -> None:
        """Onboard."""

    return reg


_ADDRESS = {
    "properties": {
        "street": {"title": "Street and number"},
        "since": {"format": "date"},
        "token": {"x-hidden": True},
    }
}
_PRIORITY = {"oneOf": [{"const": "low", "title": "Low"}, {"const": "high", "title": "High"}]}


def test_a_pydantic_tool_projects_its_nested_models() -> None:
    # ``billing`` takes no "_Address" title, and a mapping or a fixed tuple is not followed.
    assert _arguments(build_tool_catalog(_nested_registry()), "onboard") == {
        "billing": _ADDRESS,
        "companies": {
            "items": {
                "properties": {
                    "priority": _PRIORITY,
                    "office": {"title": "Head office", **_ADDRESS},
                }
            }
        },
        "shipping": _ADDRESS,
        "former": {"items": _ADDRESS},
    }


def test_a_self_referencing_model_stops_at_the_third_level() -> None:
    reg = ToolRegistry()

    @tool(reg, schema_strategy=SchemaStrategy.PYDANTIC)
    def enrol(person: _Person) -> None:
        """Enrol."""

    born = {"properties": {"born": {"format": "date"}}}
    assert _arguments(build_tool_catalog(reg), "enrol") == {
        "person": {
            "properties": {
                "born": {"format": "date"},
                "parent": born,
                "children": {"items": born},
            }
        }
    }


def _save_order(**kwargs: Any) -> dict[str, Any]:
    return {}


def _choice(name: str) -> Parameter:
    return Parameter(
        name,
        "string",
        choices=("open", "done"),
        choice_labels=(("open", "Open"), ("done", "Done")),
    )


def _nested_spec() -> SelectorSpec:
    line = Parameters.of(_choice("state"), Parameter("due", "string", format="date"))
    reads = Parameters.of(
        Parameter("order", "object", fields=line, nullable=True),
        Parameter("lines", "array", items=line, items_nullable=True),
        Parameter("totals", "array", items="string", format="decimal"),
        Parameter("note", "object", fields=Parameters.of(Parameter("text", "string"))),
    )
    return SelectorSpec(
        kind=SelectorKind.RETRIEVE, selector=_save_order, reads=reads, permissions=[Unrestricted()]
    )


_LINE = {"properties": {"state": {"oneOf": _STATUS_LABELS}, "due": {"format": "date"}}}
_NESTED_KERNEL_ARGUMENTS = {
    "order": _LINE,
    "lines": {"items": _LINE},
    "totals": {"items": {"format": "decimal"}},
}


def test_a_service_spec_projects_its_nested_parameters() -> None:
    catalog = build_tool_catalog(ToolRegistry(), service_specs={"order": _nested_spec()})

    assert _arguments(catalog, "order") == _NESTED_KERNEL_ARGUMENTS


def test_an_mcp_tool_projects_its_nested_parameters() -> None:
    server = MCPServer(name="catalog-nested")
    server.register_tool(_nested_spec(), name="order", description="An order.")

    catalog = build_tool_catalog(ToolRegistry(), mcp_server=server)

    assert _arguments(catalog, "order") == _NESTED_KERNEL_ARGUMENTS


class _Home(RootModel[_Address]):
    """Its ``$defs`` entry is itself a ``$ref``, to the address's."""


_MaybeHome = TypeAliasType("_MaybeHome", _Home | None)
_Grid = TypeAliasType("_Grid", "list[Annotated[_Grid | None, Field(title='Row')]]")


def test_a_ref_is_followed_through_others_and_a_nullable_one() -> None:
    reg = ToolRegistry()

    @tool(reg, schema_strategy=SchemaStrategy.PYDANTIC)
    def move(to: _Home, back: _MaybeHome) -> None:
        """Move."""

    assert _arguments(build_tool_catalog(reg), "move") == {"to": _ADDRESS, "back": _ADDRESS}


def test_a_ref_that_leads_back_to_itself_projects_nothing() -> None:
    reg = ToolRegistry()

    @tool(reg, schema_strategy=SchemaStrategy.PYDANTIC)
    def move(to: _Home, by: datetime.date) -> None:
        """Move."""

    # Pydantic refuses to write such a schema, so the entry is pointed at itself here.
    reg.get("move").input_schema["$defs"]["_Home"] = {"$ref": "#/$defs/_Home"}

    assert _arguments(build_tool_catalog(reg), "move") == {"by": {"format": "date"}}


def test_a_list_inside_a_list_stays_at_its_level_and_a_list_of_itself_ends() -> None:
    reg = ToolRegistry()

    @tool(reg, schema_strategy=SchemaStrategy.PYDANTIC)
    def lay_out(rows: list[list[_Company]], grid: _Grid) -> None:
        """Lay out."""

    cell = {"properties": {"priority": _PRIORITY, "office": {"title": "Head office", **_ADDRESS}}}
    row = {"title": "Row"}
    assert _arguments(build_tool_catalog(reg), "lay_out") == {
        "rows": {"items": {"items": cell}},
        "grid": {"items": {**row, "items": {**row, "items": row}}},
    }


def test_an_item_keeps_a_title_of_its_own_and_a_boolean_schema_projects_nothing() -> None:
    reg = ToolRegistry()

    @tool(reg, schema_strategy=SchemaStrategy.PYDANTIC)
    def label(
        tags: list[Annotated[str, Field(title="Tag")]],
        free: Annotated[list[Any], Field(json_schema_extra={"items": True})],
    ) -> None:
        """Label."""

    assert _arguments(build_tool_catalog(reg), "label") == {"tags": {"items": {"title": "Tag"}}}


class _Loose(BaseModel):
    nullable: Annotated[Any, WithJsonSchema({"anyOf": [True, {"type": "null"}]})]
    either: Annotated[Any, WithJsonSchema({"anyOf": [True, {"type": "string"}]})]
    pointed: _Home
    day: datetime.date


def test_a_boolean_schema_in_a_union_or_behind_a_ref_projects_nothing() -> None:
    reg = ToolRegistry()

    @tool(reg, schema_strategy=SchemaStrategy.PYDANTIC)
    def loosen(loose: _Loose) -> None:
        """Loosen."""

    # Pydantic writes ``Any`` as ``{}``, so the entry is made a boolean here.
    reg.get("loosen").input_schema["$defs"]["_Home"] = False

    assert _arguments(build_tool_catalog(reg), "loosen") == {
        "loose": {"properties": {"day": {"format": "date"}}}
    }


class _Secret(BaseModel):
    model_config = ConfigDict(json_schema_extra={"x-hidden": True})
    until: datetime.date


def test_a_flag_on_the_model_itself_hides_no_argument() -> None:
    reg = ToolRegistry()

    @tool(reg, schema_strategy=SchemaStrategy.PYDANTIC)
    def seal(
        shown: _Secret, hidden: Annotated[_Person, Field(json_schema_extra={"x-hidden": True})]
    ) -> None:
        """Seal."""

    arguments = _arguments(build_tool_catalog(reg), "seal")
    assert arguments["shown"] == {"properties": {"until": {"format": "date"}}}
    assert arguments["hidden"]["x-hidden"] is True


class _StatesFilterSet(django_filters.FilterSet):
    states = django_filters.MultipleChoiceFilter(
        field_name="name", choices=[("open", "Open"), ("done", "Done")]
    )

    class Meta:
        model = Widget
        fields: list[str] = []


def test_a_multiple_choice_filter_labels_its_elements() -> None:
    spec = SelectorSpec(
        kind=SelectorKind.LIST,
        selector=lambda: Widget.objects.all(),
        filter_set=_StatesFilterSet,
        permissions=[Unrestricted()],
    )
    catalog = build_tool_catalog(ToolRegistry(), service_specs={"widgets": spec})

    assert _arguments(catalog, "widgets") == {"states": {"items": {"oneOf": _STATUS_LABELS}}}


def test_a_parameter_states_a_title_and_a_flag_through_its_schema_extra() -> None:
    extra = {"title": "Reference", "x-hidden": True}
    code = Parameter("code", "string", json_schema_extra=extra)
    reads = Parameters.of(code, Parameter("order", "object", fields=Parameters.of(code)))
    spec = SelectorSpec(
        kind=SelectorKind.RETRIEVE, selector=_save_order, reads=reads, permissions=[Unrestricted()]
    )
    catalog = build_tool_catalog(ToolRegistry(), service_specs={"find": spec})

    assert _arguments(catalog, "find") == {"code": extra, "order": {"properties": {"code": extra}}}


def test_nothing_but_the_display_keys_leaves_the_server_at_any_level() -> None:
    reg = _nested_registry()

    @tool(reg)
    def bounded(
        max_size: Annotated[
            int,
            Field(
                title="Max size",
                description="How big.",
                examples=[3],
                ge=1,
                json_schema_extra={"x-hidden": True},
            ),
        ] = 1,
    ) -> None:
        """Bounded."""

    catalog = build_tool_catalog(reg, service_specs={"order": _nested_spec()})
    assert _arguments(catalog, "bounded") == {"max_size": {"x-hidden": True}}

    seen: set[str] = set()
    nodes = [node for entry in catalog for node in entry.get("arguments", {}).values()]
    while nodes:
        node = nodes.pop()
        assert node
        assert node.keys() <= {"title", "format", "oneOf", "x-hidden", "properties", "items"}
        assert all(choice.keys() <= {"const", "title"} for choice in node.get("oneOf", ()))
        seen |= node.keys()
        nodes += node.get("properties", {}).values()
        nodes += [node["items"]] if "items" in node else []
    assert seen == {"title", "format", "oneOf", "x-hidden", "properties", "items"}


_STATES = [("open", "Open"), ("done", "Done")]
_LABELLED = {"oneOf": [{"const": "open", "title": "Open"}, {"const": "done", "title": "Done"}]}


class _PerCallFilterSet(django_filters.FilterSet):
    agent_only = django_filters.ChoiceFilter(field_name="name", choices=_STATES)
    mcp_only = django_filters.ChoiceFilter(field_name="name", choices=_STATES)

    class Meta:
        model = Widget
        fields: list[str] = []

    @classmethod
    def filters_for_call(cls, *, call_context: dict[str, Any]) -> tuple[str, ...]:
        """Each route keeps its own filter, so only the stamp it is asked under can pass."""
        return ("agent_only",) if call_transport(call_context) == "agent" else ("mcp_only",)


def _widgets() -> Any:
    return Widget.objects.all()


def _per_call_spec() -> SelectorSpec:
    return SelectorSpec(
        kind=SelectorKind.LIST,
        selector=_widgets,
        filter_set=_PerCallFilterSet,
        permissions=[Unrestricted()],
    )


def test_a_service_spec_lists_the_filters_the_agent_stamp_keeps() -> None:
    catalog = build_tool_catalog(ToolRegistry(), service_specs={"widgets": _per_call_spec()})
    offered = SpecToolset(
        {"widgets": _per_call_spec()}, descriptions={"widgets": "Widgets."}
    )._tool_defs["widgets"]

    assert _arguments(catalog, "widgets") == {"agent_only": _LABELLED}
    assert offered.parameters_json_schema["properties"].keys() >= {"agent_only"}
    assert "mcp_only" not in offered.parameters_json_schema["properties"]


def test_an_mcp_tool_lists_the_filters_the_mcp_stamp_keeps() -> None:
    server = MCPServer(name="catalog-per-call")
    server.register_tool(_per_call_spec(), name="widgets", description="Widgets.", paginate=True)

    catalog = build_tool_catalog(ToolRegistry(), mcp_server=server)
    listed = server.list_tools(user=AnonymousUser())["tools"]

    assert _arguments(catalog, "widgets") == {"mcp_only": _LABELLED}
    assert set(listed[0]["inputSchema"]["properties"]) & {"agent_only", "mcp_only"} == {"mcp_only"}


class _ByActionFilterSet(django_filters.FilterSet):
    named = django_filters.ChoiceFilter(field_name="name", choices=_STATES)

    class Meta:
        model = Widget
        fields: list[str] = []

    @classmethod
    def filters_for_call(cls, *, call_context: dict[str, Any]) -> tuple[str, ...]:
        return ("named",) if call_context.get("action") == "widgets" else ()


def _by_action_spec() -> SelectorSpec:
    return SelectorSpec(
        kind=SelectorKind.LIST,
        selector=_widgets,
        filter_set=_ByActionFilterSet,
        permissions=[Unrestricted()],
    )


@pytest.mark.django_db
def test_a_service_spec_lists_offers_and_accepts_a_filter_kept_for_its_action() -> None:
    spec = _by_action_spec()
    toolset = SpecToolset({"widgets": spec}, descriptions={"widgets": "Widgets."})
    catalog = build_tool_catalog(ToolRegistry(), service_specs={"widgets": spec})
    user = User.objects.create(username="catalog-action")
    Widget.objects.create(name="open", price=1, owner=user)
    Widget.objects.create(name="done", price=2, owner=user)

    result = toolset._call_spec(spec, user, {"named": "open"}, ctx=ctx_for(user), label="widgets")

    assert _arguments(catalog, "widgets") == {"named": _LABELLED}
    assert "named" in toolset._tool_defs["widgets"].parameters_json_schema["properties"]
    assert len(result["items"]) == 1


def test_an_mcp_tool_lists_a_filter_kept_for_its_action() -> None:
    server = MCPServer(name="catalog-action")
    server.register_tool(_by_action_spec(), name="widgets", description="Widgets.", paginate=True)

    catalog = build_tool_catalog(ToolRegistry(), mcp_server=server)
    listed = server.list_tools(user=AnonymousUser())["tools"][0]["inputSchema"]["properties"]

    assert _arguments(catalog, "widgets") == {"named": _LABELLED}
    assert "named" in listed
