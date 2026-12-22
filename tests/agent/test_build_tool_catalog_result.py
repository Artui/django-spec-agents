from __future__ import annotations

import datetime
import gc
import importlib
import weakref
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest
from django.contrib.auth.models import AnonymousUser
from django.utils import translation
from django_service_specs import (
    AFFORDANCES_KEY,
    FieldMarking,
    Output,
    OutputField,
    Parameter,
    Parameters,
    SelectorKind,
    SelectorSpec,
    ServiceSpec,
    Unrestricted,
    Validator,
    ValueFormatter,
)
from django_spec_mcp import MCPServer

from django_spec_agents import ToolRegistry
from django_spec_agents.agent.build_tool_catalog import build_tool_catalog
from django_spec_agents.integrations.utils import tool_pages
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


class _CountingPresenter(RowPresenter):
    """A presenter that counts how often it is asked what it returns."""

    calls = 0

    def output(self) -> Output:
        self.calls += 1
        return super().output()


def _counting() -> _CountingPresenter:
    return _CountingPresenter(*_invoice().output())


def _silent() -> _CountingPresenter:
    return _CountingPresenter(OutputField("id", "integer"), OutputField("note", "string"))


def test_a_second_build_over_service_specs_asks_no_presenter_for_its_output() -> None:
    listed, single = _counting(), _counting()
    specs = {
        "t": _list_spec(listed),
        "u": replace(_retrieve_spec(), presenter=single),
    }
    first = build_tool_catalog(ToolRegistry(), service_specs=specs)
    listed.calls = single.calls = 0

    second = build_tool_catalog(ToolRegistry(), service_specs=specs)

    assert (listed.calls, single.calls) == (0, 0)
    assert second == first


def test_a_second_build_over_an_mcp_server_asks_no_more_than_its_own_listing_does() -> None:
    presenter = _counting()
    server = MCPServer(name="catalog-result-mcp-memo")
    server.register_tool(_list_spec(presenter), name="t", description="Invoices.", paginate=True)
    first = build_tool_catalog(ToolRegistry(), mcp_server=server)
    presenter.calls = 0
    list(tool_pages(server, user=AnonymousUser()))
    listing, presenter.calls = presenter.calls, 0

    second = build_tool_catalog(ToolRegistry(), mcp_server=server)

    assert presenter.calls <= listing
    assert second == first


def test_a_spec_with_no_result_to_describe_is_also_resolved_only_once() -> None:
    presenter = _silent()
    specs = {"t": _list_spec(presenter)}
    build_tool_catalog(ToolRegistry(), service_specs=specs)
    presenter.calls = 0

    entry = _entry(service_specs=specs)

    assert presenter.calls == 0
    assert "result" not in entry


def test_two_sources_compiling_to_one_spec_share_its_result() -> None:
    presenter = _counting()
    spec = _list_spec(presenter)

    class Source:
        def as_kernel_spec(self) -> SelectorSpec:
            return spec

    first, second = Source(), Source()
    entry = _entry(service_specs={"t": first})
    presenter.calls = 0

    again = _entry(service_specs={"t": second})

    assert presenter.calls == 0
    assert again["result"] == entry["result"]


def test_changing_a_returned_result_does_not_change_the_next_build() -> None:
    specs = {"t": _list_spec()}
    expected = {"rows": "items", "fields": _ROLES}

    for _ in range(2):
        result = _entry(service_specs=specs)["result"]
        assert result == expected
        result["fields"]["due_at"]["kind"] = "changed"
        del result["fields"]["id"], result["rows"]

    assert _entry(service_specs=specs)["result"] == expected


def test_two_equal_specs_are_each_described_as_they_were_first_seen() -> None:
    presenter = _counting()
    spec = _retrieve_spec()
    first = replace(spec, presenter=presenter)
    second = replace(spec, presenter=presenter)
    assert first == second and first is not second

    before = _entry(service_specs={"t": first})["result"]
    presenter._output = Output((OutputField("number", "string", marking=FieldMarking.label()),))

    assert _entry(service_specs={"t": second})["result"] == {
        "fields": {"number": {"role": "label"}}
    }
    assert _entry(service_specs={"t": first})["result"] == before == {"fields": _ROLES}


def test_a_collected_spec_leaves_no_entry_behind() -> None:
    module = importlib.import_module("django_spec_agents.agent.build_tool_catalog")
    held = getattr(module, "_RESULTS", {})
    spec = _list_spec()
    build_tool_catalog(ToolRegistry(), service_specs={"t": spec})
    key, alive = id(spec), weakref.ref(spec)
    assert key in held

    del spec
    gc.collect()

    assert alive() is None
    assert key not in held


def test_a_resolution_that_raised_is_tried_again_on_the_next_build() -> None:
    class Flaky(RowPresenter):
        failed = False

        def output(self) -> Output:
            if not self.failed:
                self.failed = True
                raise RuntimeError("not ready")
            return super().output()

    specs = {"t": _list_spec(Flaky(*_invoice().output()))}
    with pytest.raises(RuntimeError, match="not ready"):
        build_tool_catalog(ToolRegistry(), service_specs=specs)

    assert _entry(service_specs=specs)["result"] == {"rows": "items", "fields": _ROLES}


class _WordedInPlace(Validator):
    """A Validator that words its argument in the language active when asked."""

    def parameters(self) -> Parameters:
        german = translation.get_language() == "de"
        status = Parameter(
            "status",
            "string",
            choices=("open",),
            choice_labels=(("open", "Offen" if german else "Opened"),),
            json_schema_extra={"title": "Aktueller Stand" if german else "Current state"},
        )
        return Parameters.of(status)

    def validate(self, arguments: Any, context: Any) -> dict[str, Any]:
        return dict(arguments)


def test_argument_wording_follows_the_active_language_on_a_second_build() -> None:
    spec = ServiceSpec(
        service=lambda data: _row(),
        validator=_WordedInPlace(),
        presenter=_invoice(),
        atomic=False,
        permissions=[Unrestricted()],
    )

    def shown(language: str) -> tuple[str, str]:
        with translation.override(language):
            status = _entry(service_specs={"t": spec})["arguments"]["status"]
        return status["title"], status["oneOf"][0]["title"]

    assert shown("en") == ("Current state", "Opened")
    assert shown("de") == ("Aktueller Stand", "Offen")
