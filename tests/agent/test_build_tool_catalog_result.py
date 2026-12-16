from __future__ import annotations

import datetime
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest
from django_service_specs import (
    AFFORDANCES_KEY,
    FieldMarking,
    OutputField,
    Parameter,
    Parameters,
    SelectorKind,
    SelectorSpec,
    ServiceSpec,
    Unrestricted,
    ValueFormatter,
)
from django_spec_mcp import MCPServer

from django_spec_agents import ToolRegistry
from django_spec_agents.agent.build_tool_catalog import build_tool_catalog
from django_spec_agents.spec_tools import SpecToolset
from tests.spec_tools.kernel_specs import RowPresenter, widget_input
from tests.spec_tools.test_spec_toolset import ctx_for

_DUE = datetime.datetime(2026, 3, 1, 9, 30, tzinfo=datetime.UTC)

_ROLES = {
    "id": {"role": "handle"},
    "number": {"role": "label"},
    "due_at": {"role": "content", "kind": "moment"},
}


def _invoice() -> RowPresenter:
    """A row with a handle, a label, a formatted moment, a hidden field and plain content."""
    return RowPresenter(
        OutputField("id", "integer", marking=FieldMarking.handle()),
        OutputField("number", "string", marking=FieldMarking.label()),
        OutputField("due_at", "string", format="date-time", marking=FieldMarking.timestamp()),
        OutputField("secret", "string", marking=FieldMarking.hidden()),
        OutputField("note", "string"),
    )


def _row(pk: int = 1) -> SimpleNamespace:
    return SimpleNamespace(id=pk, number="INV-1", due_at=_DUE, secret="s", note="n")


def _rows(user: Any) -> list[Any]:
    return [_row()]


def _one(user: Any, pk: int) -> Any:
    return _row(pk)


def _list_spec(presenter: RowPresenter | None = None) -> SelectorSpec:
    return SelectorSpec(
        kind=SelectorKind.LIST,
        selector=_rows,
        presenter=presenter or _invoice(),
        permissions=[Unrestricted()],
    )


def _linked_spec() -> SelectorSpec:
    close = ServiceSpec(service=lambda: None, atomic=False, permissions=[Unrestricted()])
    return SelectorSpec(
        kind=SelectorKind.LIST,
        selector=lambda user: [vars(_row())],
        presenter=_invoice(),
        affordances={"close": close},
        permissions=[Unrestricted()],
    )


def _retrieve_spec() -> SelectorSpec:
    return SelectorSpec(
        kind=SelectorKind.RETRIEVE,
        selector=_one,
        reads=Parameters.of(Parameter("pk", "integer", required=True)),
        presenter=_invoice(),
        permissions=[Unrestricted()],
    )


def _many_spec(*, allow_none: bool = False) -> ServiceSpec:
    return ServiceSpec(
        service=lambda: [_row()],
        presenter=_invoice(),
        returns_many=True,
        allow_none=allow_none,
        atomic=False,
        permissions=[Unrestricted()],
    )


def _entry(**sources: Any) -> dict[str, Any]:
    (entry,) = [e for e in build_tool_catalog(ToolRegistry(), **sources) if e["name"] == "t"]
    return entry


def test_a_list_spec_entry_addresses_its_row_fields_under_items() -> None:
    assert _entry(service_specs={"t": _list_spec()})["result"] == {
        "rows": "items",
        "fields": _ROLES,
    }


def test_a_retrieve_spec_entry_describes_the_single_row() -> None:
    assert _entry(service_specs={"t": _retrieve_spec()})["result"] == {"fields": _ROLES}


@pytest.mark.parametrize("allow_none", [False, True], ids=["rows", "rows-or-none"])
def test_a_service_returning_many_addresses_its_rows_under_items(allow_none: bool) -> None:
    assert _entry(service_specs={"t": _many_spec(allow_none=allow_none)})["result"] == {
        "rows": "items",
        "fields": _ROLES,
    }


def test_a_service_validating_many_rows_addresses_them_under_items() -> None:
    spec = ServiceSpec(
        service=lambda data: [_row()],
        validator=widget_input(),
        presenter=_invoice(),
        many=True,
        atomic=False,
        permissions=[Unrestricted()],
    )
    assert _entry(service_specs={"t": spec})["result"] == {"rows": "items", "fields": _ROLES}


def test_a_service_reread_through_a_list_selector_addresses_its_rows_under_items() -> None:
    spec = ServiceSpec(
        service=lambda: None,
        output_selector_spec=_list_spec().derive(permissions=None),
        atomic=False,
        permissions=[Unrestricted()],
    )
    assert _entry(service_specs={"t": spec})["result"] == {"rows": "items", "fields": _ROLES}


def test_a_spec_with_links_names_its_affordances_a_handle() -> None:
    fields = _entry(service_specs={"t": _linked_spec()})["result"]["fields"]
    assert fields == {**_ROLES, AFFORDANCES_KEY: {"role": "handle"}}


def test_a_spec_with_nothing_to_say_has_no_result_key() -> None:
    assert "result" not in _entry(
        service_specs={
            "t": _list_spec(
                RowPresenter(OutputField("id", "integer"), OutputField("note", "string"))
            )
        }
    )


def test_a_service_without_output_has_no_result_key() -> None:
    spec = ServiceSpec(service=lambda: None, atomic=False, permissions=[Unrestricted()])
    assert "result" not in _entry(service_specs={"t": spec})


def test_a_paged_mcp_tool_entry_addresses_its_rows_under_items() -> None:
    server = MCPServer(name="catalog-result-mcp")
    server.register_tool(_list_spec(), name="t", description="Invoices.", paginate=True)
    assert _entry(mcp_server=server)["result"] == {"rows": "items", "fields": _ROLES}


def test_an_unpaged_mcp_list_entry_still_addresses_its_rows_under_items() -> None:
    server = MCPServer(name="catalog-result-mcp-unpaged")
    server.register_tool(_list_spec(), name="t", description="Invoices.")
    assert _entry(mcp_server=server)["result"] == {"rows": "items", "fields": _ROLES}


def test_an_mcp_entry_with_links_names_its_affordances_a_handle() -> None:
    server = MCPServer(name="catalog-result-mcp-links")
    server.register_tool(_linked_spec(), name="t", description="Invoices.", paginate=True)
    assert _entry(mcp_server=server)["result"] == {
        "rows": "items",
        "fields": {**_ROLES, AFFORDANCES_KEY: {"role": "handle"}},
    }


def test_an_mcp_retrieve_entry_describes_the_single_row() -> None:
    server = MCPServer(name="catalog-result-mcp-one")
    server.register_tool(_retrieve_spec(), name="t", description="One invoice.")
    assert _entry(mcp_server=server)["result"] == {"fields": _ROLES}


@pytest.mark.parametrize(
    ("spec", "args"),
    [(_list_spec(), {}), (_retrieve_spec(), {"pk": 1}), (_many_spec(), {}), (_linked_spec(), {})],
    ids=["list", "one", "many", "links"],
)
def test_each_result_field_is_a_key_of_the_payload_the_toolset_returns(
    spec: SelectorSpec, args: dict[str, Any]
) -> None:
    result = _entry(service_specs={"t": spec})["result"]
    toolset = SpecToolset({"t": spec})
    payload = toolset._call_spec(spec, None, args, ctx=ctx_for(None), label="t")
    rows = payload[result["rows"]] if "rows" in result else [payload]
    assert rows
    for row in rows:
        assert set(result["fields"]) <= set(row)


async def test_a_field_keeps_its_kind_on_a_call_that_asks_for_raw_values() -> None:
    marking = FieldMarking(
        formatter=ValueFormatter(lambda v: f"${v}", "string", kind="amount", raw_on_request=True)
    )
    spec = replace(
        _retrieve_spec(),
        selector=lambda *, pk: {"amount": "9.50"},
        presenter=RowPresenter(OutputField("amount", "string", marking=marking)),
    )
    toolset = SpecToolset({"t": spec})

    entry = _entry(service_specs={"t": spec})
    raw = await toolset.call_tool("t", {"pk": 1, "raw_values": True}, ctx_for(None), None)

    assert raw == {"amount": "9.50"}
    assert entry["result"] == {"fields": {"amount": {"role": "content", "kind": "amount"}}}
    assert "arguments" not in entry
