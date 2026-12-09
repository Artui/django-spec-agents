from __future__ import annotations

import datetime
import enum
import json
from typing import Annotated, Any, Literal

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
from pydantic import Field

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


def test_nothing_but_the_four_keys_leaves_the_server() -> None:
    reg = ToolRegistry()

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

    assert _arguments(build_tool_catalog(reg), "bounded") == {"max_size": {"x-hidden": True}}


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
