from __future__ import annotations

import logging
from typing import Any

import pytest
from django.contrib.auth.models import AnonymousUser
from django.core.exceptions import ImproperlyConfigured
from django_service_specs import (
    Affordance,
    FieldMarking,
    OutputField,
    Parameter,
    Parameters,
    SelectorKind,
    SelectorSpec,
    ServerArguments,
    ServiceSpec,
    SpecLink,
    ValueFormatter,
)
from django_spec_mcp import MCPServer

from django_spec_agents.spec_tools import SpecToolset
from tests.spec_tools.kernel_specs import RowPresenter, allow
from tests.spec_tools.test_spec_toolset import ctx_for

_NUMBER = Parameter("number", "string", required=True)
_NOTE = Parameter("note", "string")
_UPPER = ValueFormatter(render=lambda value: str(value).upper(), produces="string")


def _void(**_: Any) -> None: ...


def _target(*, met: bool = True) -> ServiceSpec:
    return ServiceSpec(
        service=_void,
        atomic=False,
        permissions=allow(),
        reads=Parameters((_NUMBER, _NOTE)),
        affordances=[Affordance(code="closed", reason="Closed.", when=lambda **_: met)],
    )


def _rows(**_: Any) -> list[dict[str, str]]:
    return [{"number": "a-1", "label": "x"}, {"number": "a-2", "label": "y"}]


def _row(**_: Any) -> dict[str, str]:
    return {"number": "a-1", "label": "x"}


def _orders(
    affordances: dict[str, Any] | None,
    *,
    kind: SelectorKind = SelectorKind.LIST,
    number: OutputField | None = None,
) -> SelectorSpec:
    return SelectorSpec(
        kind=kind,
        selector=_rows if kind is SelectorKind.LIST else _row,
        presenter=RowPresenter(
            number or OutputField("number", "string"), OutputField("label", "string")
        ),
        affordances=affordances,
        permissions=allow(),
    )


async def _payload(specs: dict[str, Any], name: str, **options: Any) -> Any:
    toolset = SpecToolset(specs, descriptions={key: key for key in specs}, **options)
    tools = await toolset.get_tools(ctx_for(AnonymousUser()))
    return await toolset.call_tool(name, {}, ctx_for(AnonymousUser()), tools[name])


async def _mcp_payload(specs: dict[str, Any], name: str) -> Any:
    server = MCPServer(name="links")
    for key, spec in specs.items():
        server.register_tool(spec, name=key, description=key)
    result = await server.acall_tool(name, {}, user=AnonymousUser())
    return result["structuredContent"]


@pytest.mark.django_db
async def test_each_row_of_a_list_names_the_mounted_tool_and_its_arguments():
    """An available link to a mounted spec carries ``tool`` and the row's ``arguments``."""
    cancel = _target()
    payload = await _payload({"orders": _orders({"cancel": cancel}), "cancel": cancel}, "orders")

    assert [row["affordances"] for row in payload["items"]] == [
        {"cancel": {"available": True, "tool": "cancel", "arguments": {"number": "a-1"}}},
        {"cancel": {"available": True, "tool": "cancel", "arguments": {"number": "a-2"}}},
    ]


@pytest.mark.django_db
async def test_a_retrieve_row_names_the_mounted_tool():
    """A single presented row is linked as a list's rows are."""
    cancel = _target()
    orders = _orders({"cancel": cancel}, kind=SelectorKind.RETRIEVE)

    payload = await _payload({"order": orders, "cancel": cancel}, "order")

    assert payload["affordances"]["cancel"]["tool"] == "cancel"


@pytest.mark.django_db
async def test_a_link_to_a_spec_not_in_the_toolset_is_left_as_it_was():
    """A target no tool here holds keeps its plain answer."""
    payload = await _payload({"orders": _orders({"cancel": _target()})}, "orders")

    assert payload["items"][0]["affordances"] == {"cancel": {"available": True}}


@pytest.mark.django_db
async def test_a_link_names_a_copy_only_when_the_list_links_to_the_copy():
    """A link to the original names no tool when the toolset holds a copy of it."""
    original = _target()
    copy = original.derive()
    toolset = {"cancel": copy}

    unlinked = await _payload({"orders": _orders({"cancel": original}), **toolset}, "orders")
    linked = await _payload({"orders": _orders({"cancel": copy}), **toolset}, "orders")

    assert unlinked["items"][0]["affordances"] == {"cancel": {"available": True}}
    assert linked["items"][0]["affordances"]["cancel"]["tool"] == "cancel"


@pytest.mark.django_db
async def test_an_unavailable_link_names_no_tool():
    """A refused link keeps its answer and is given no tool."""
    cancel = _target(met=False)
    payload = await _payload({"orders": _orders({"cancel": cancel}), "cancel": cancel}, "orders")

    assert payload["items"][0]["affordances"] == {
        "cancel": {"available": False, "code": "closed", "reason": "Closed."}
    }


@pytest.mark.django_db
async def test_an_argument_the_server_fills_is_left_out():
    """The target's ``tool_server_arguments`` answer for ``number``, so the link omits it."""
    cancel = _target()
    link = SpecLink(cancel, arguments={"number": "number", "note": "label"})
    payload = await _payload(
        {"orders": _orders({"cancel": link}), "cancel": cancel},
        "orders",
        tool_server_arguments={"cancel": ServerArguments(values={"number": "a-9"})},
    )

    assert payload["items"][0]["affordances"]["cancel"]["arguments"] == {"note": "x"}


@pytest.mark.django_db
async def test_a_spec_mounted_twice_names_no_tool(caplog):
    """Two tools hold the target, so the link has no one name and is left as it was."""
    cancel = _target()
    specs = {"orders": _orders({"cancel": cancel}), "cancel": cancel, "void": cancel}

    with caplog.at_level(logging.WARNING, logger="django_spec_agents.spec_tools"):
        payload = await _payload(specs, "orders")

    assert payload["items"][0]["affordances"] == {"cancel": {"available": True}}
    assert sorted(caplog.records[-1].args[1]) == ["cancel", "void"]


@pytest.mark.django_db
async def test_arguments_are_read_before_the_projection_formats_the_row():
    """The row reads as formatted, while its link sends the value the target takes."""
    cancel = _target()
    number = OutputField("number", "string", marking=FieldMarking.formatted(_UPPER))
    orders = _orders({"cancel": cancel}, number=number)

    row = (await _payload({"orders": orders, "cancel": cancel}, "orders"))["items"][0]

    assert row["number"] == "A-1"
    assert row["affordances"]["cancel"]["arguments"] == {"number": "a-1"}


@pytest.mark.django_db
@pytest.mark.parametrize("kind", [SelectorKind.LIST, SelectorKind.RETRIEVE])
async def test_the_payload_equals_mcp_structured_content(kind):
    """The same spec and rows answer each row's affordances alike on agents and on MCP."""
    cancel, refund = _target(), _target(met=False)
    link = SpecLink(cancel, arguments={"number": "number", "note": "label"})
    affordances = {"cancel": link, "refund": refund, "elsewhere": _target()}
    specs = {"orders": _orders(affordances, kind=kind), "cancel": cancel, "refund": refund}

    ours, theirs = await _payload(specs, "orders"), await _mcp_payload(specs, "orders")

    assert (
        ours["items" if kind is SelectorKind.LIST else "affordances"]
        == theirs["items" if kind is SelectorKind.LIST else "affordances"]
    )


async def test_the_return_schema_advertises_a_link_s_tool_and_arguments():
    """Each linked answer's schema names ``tool`` and ``arguments``, as MCP's does."""
    cancel = _target()
    toolset = SpecToolset({"orders": _orders({"cancel": cancel}), "cancel": cancel})
    tools = await toolset.get_tools(ctx_for(AnonymousUser()))

    row = tools["orders"].tool_def.return_schema["properties"]["items"]["items"]
    answer = row["properties"]["affordances"]["properties"]["cancel"]["properties"]

    assert answer["tool"] == {"type": "string"}
    assert answer["arguments"] == {"type": "object"}


async def test_a_malformed_link_is_refused_at_build_naming_the_tool():
    """A link binding a read to a field the rows lack is refused before any call."""
    link = SpecLink(_target(), arguments={"number": "missing"})

    with pytest.raises(ImproperlyConfigured, match="SpecToolset tool 'orders'.*'missing'"):
        SpecToolset({"orders": _orders({"cancel": link})})


async def test_a_spec_without_links_advertises_no_answers():
    """A selector declaring no affordances gains no link keys."""
    toolset = SpecToolset({"orders": _orders(None)})
    tools = await toolset.get_tools(ctx_for(AnonymousUser()))

    row = tools["orders"].tool_def.return_schema["properties"]["items"]["items"]

    assert "affordances" not in row["properties"]


@pytest.mark.django_db
async def test_a_service_presenting_nothing_is_left_as_it_was():
    """A linked service whose output selector presents no row has nothing to link."""
    cancel = _target()
    place = ServiceSpec(
        service=_void,
        atomic=False,
        permissions=allow(),
        output_selector_spec=SelectorSpec(
            kind=SelectorKind.RETRIEVE,
            selector=lambda result: result,
            presenter=RowPresenter(OutputField("number", "string")),
            affordances={"cancel": cancel},
        ),
    )

    assert await _payload({"place": place, "cancel": cancel}, "place") is None


async def test_a_link_bound_to_a_hidden_field_is_refused_at_build():
    """A hidden field never reaches a link's arguments: the spec is refused, naming the tool."""
    number = OutputField("number", "string", marking=FieldMarking.hidden())
    link = SpecLink(_target(), arguments={"number": "number"})

    with pytest.raises(ImproperlyConfigured, match="SpecToolset tool 'orders'.*HIDDEN"):
        SpecToolset({"orders": _orders({"cancel": link}, number=number)})


@pytest.mark.django_db
async def test_an_equal_spec_mounted_in_its_place_names_no_tool():
    """The target is matched by identity: an equal spec is another declaration."""
    cancel = _target()
    twin = ServiceSpec(
        service=cancel.service,
        atomic=False,
        permissions=cancel.permissions,
        reads=cancel.reads,
        affordances=cancel.affordances,
    )
    assert twin == cancel

    payload = await _payload({"orders": _orders({"cancel": cancel}), "twin": twin}, "orders")

    assert payload["items"][0]["affordances"] == {"cancel": {"available": True}}


def test_a_link_on_a_spec_with_no_output_is_refused_at_build():
    """With no output schema to bind against, the toolset still binds the link at build."""
    resolving = ServiceSpec(
        service=_void,
        atomic=False,
        permissions=allow(),
        instance_selector_spec=SelectorSpec(
            kind=SelectorKind.RETRIEVE,
            selector=_row,
            reads=Parameters((Parameter("order_id", "string", required=True),)),
        ),
    )
    orders = SelectorSpec(
        kind=SelectorKind.LIST,
        selector=_rows,
        affordances={"cancel": resolving},
        permissions=allow(),
    )

    with pytest.raises(ImproperlyConfigured, match="SpecToolset tool 'orders'.*'order_id'"):
        SpecToolset({"orders": orders})


@pytest.mark.django_db
async def test_an_override_calling_super_keeps_the_links():
    """``render_output``'s default names the tool, so an override through ``super()`` keeps it."""

    class Stamped(SpecToolset):
        def render_output(self, spec, result, **kwargs):
            return {**super().render_output(spec, result, **kwargs), "stamped": True}

    cancel = _target()
    toolset = Stamped(
        {"order": _orders({"cancel": cancel}, kind=SelectorKind.RETRIEVE), "cancel": cancel},
        descriptions={"order": "order", "cancel": "cancel"},
    )
    tools = await toolset.get_tools(ctx_for(AnonymousUser()))

    payload = await toolset.call_tool("order", {}, ctx_for(AnonymousUser()), tools["order"])

    assert payload["stamped"] is True
    assert payload["affordances"]["cancel"]["tool"] == "cancel"
