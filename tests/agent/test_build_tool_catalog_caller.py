from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import django_filters
import pytest
from django.contrib.auth.models import AnonymousUser, User
from django.test import RequestFactory
from django_service_specs import (
    Affordance,
    PermissionCheck,
    SelectorKind,
    SelectorSpec,
    ServiceSpec,
    Unrestricted,
)
from django_spec_mcp import JsonRpcError, JsonRpcErrorCode, MCPServer
from django_spec_mcp.config.build_mcp_config import build_mcp_config

from django_spec_agents import ToolRegistry
from django_spec_agents.agent.build_tool_catalog import build_tool_catalog
from django_spec_agents.integrations.mcp import MCPToolset
from tests.spec_tools.testapp.models import Widget

_STAFF = User(pk=1, username="staff", is_staff=True)
_GUEST = User(pk=2, username="guest")
_PER_CALLER = [
    pytest.param({"filter_listings_by_permissions": True}, id="permissions"),
    pytest.param({"per_caller_tool_schemas": True}, id="schemas"),
]


class _StaffOnly(PermissionCheck):
    def has_permission(self, principal: Any, spec: Any) -> bool:
        return bool(getattr(principal, "is_staff", False))


class _StaffFilterSet(django_filters.FilterSet):
    secret = django_filters.ChoiceFilter(field_name="name", choices=[("a", "Apple")])
    shown = django_filters.ChoiceFilter(field_name="name", choices=[("b", "Banana")])

    class Meta:
        model = Widget
        fields: list[str] = []

    @classmethod
    def filters_for_call(cls, *, call_context: dict[str, Any]) -> tuple[str, ...]:
        return ("secret", "shown") if call_context.get("staff") else ("shown",)


def _who(request: Any, token: Any) -> dict[str, Any]:
    return {"staff": bool(getattr(token.user, "is_staff", False))}


def _gate(binding: Any, call_context: Mapping[str, Any]) -> bool:
    return binding.name != "staff_report" or call_context["staff"]


def _spec(*, staff_only: bool = False, open_now: bool = True) -> ServiceSpec:
    unmet = Affordance(code="closed", reason="Closed.", when=lambda: open_now)
    return ServiceSpec(
        service=lambda: {},
        atomic=False,
        permissions=[_StaffOnly() if staff_only else Unrestricted()],
        affordances=[unmet],
    )


def _server(*, staff_only: bool = False, config: Mapping[str, Any] | None = None, **kw: Any) -> Any:
    server = MCPServer(
        name="catalog-caller",
        config=build_mcp_config(**(config or {})),
        call_context_base=_who,
        **kw,
    )
    server.register_tool(_spec(), name="ping", description="Ping.")
    server.register_tool(
        _spec(staff_only=staff_only), name="staff_report", description="Every salary."
    )
    server.register_tool(_spec(open_now=False), name="close_books", description="Close.")
    return server


def _names(server: Any, user: Any, **kwargs: Any) -> list[str]:
    catalog = build_tool_catalog(ToolRegistry(), mcp_server=server, user=user, **kwargs)
    return [entry["name"] for entry in catalog]


_EVERY = ["ping", "staff_report", "close_books"]
_OPEN = ["ping", "close_books"]


@pytest.mark.parametrize("page_size", [1, 100])
def test_the_catalog_names_the_tools_the_agent_is_given(page_size: int) -> None:
    server = _server(tool_gate=_gate, config={"page_size": page_size})
    for user, names in ((_STAFF, _EVERY), (_GUEST, _OPEN), (AnonymousUser(), _OPEN)):
        request = RequestFactory().get("/")
        request.user = user
        offered = MCPToolset(server, request)._load_tool_defs(request.user)

        assert _names(server, user, request=request) == [each.name for each in offered] == names


def test_the_catalog_follows_the_listings_permission_filter() -> None:
    server = _server(staff_only=True, config={"filter_listings_by_permissions": True})

    assert (_names(server, _STAFF), _names(server, _GUEST)) == (_EVERY, _OPEN)


def test_the_catalog_shows_each_caller_the_arguments_declared_to_them() -> None:
    server = MCPServer(
        name="catalog-schemas",
        config=build_mcp_config(per_caller_tool_schemas=True),
        call_context_base=_who,
    )
    spec = SelectorSpec(
        kind=SelectorKind.LIST,
        selector=lambda: Widget.objects.all(),
        filter_set=_StaffFilterSet,
        permissions=[Unrestricted()],
    )
    server.register_tool(spec, name="widgets", description="Widgets.", paginate=True)

    shown = [
        set(build_tool_catalog(ToolRegistry(), mcp_server=server, user=user)[0]["arguments"])
        for user in (_STAFF, _GUEST)
    ]

    assert shown == [{"secret", "shown"}, {"shown"}]


def test_a_gate_reads_the_request_the_catalog_was_given() -> None:
    def gate(binding: Any, call_context: Mapping[str, Any]) -> bool:
        return "X-Report" in call_context["request"].headers

    request = RequestFactory().get("/", headers={"X-Report": "1"})

    assert _names(_server(tool_gate=gate), _GUEST, request=request) == _EVERY
    assert _names(_server(tool_gate=gate), _GUEST) == []


def test_a_gated_server_with_no_caller_is_refused() -> None:
    with pytest.raises(ValueError, match="lists its tools per caller.*pass user="):
        build_tool_catalog(ToolRegistry(), mcp_server=_server(tool_gate=_gate))


@pytest.mark.parametrize("config", _PER_CALLER)
def test_a_server_set_to_list_per_caller_is_refused_with_no_caller(config: dict[str, Any]) -> None:
    with pytest.raises(ValueError, match="lists its tools per caller"):
        build_tool_catalog(ToolRegistry(), mcp_server=_server(config=config))


def test_a_server_that_lists_the_same_for_everyone_needs_no_caller() -> None:
    server = _server(staff_only=True)

    assert _names(server, None) == _names(server, _GUEST) == _EVERY


def test_a_spec_sharing_a_hidden_tools_name_is_left_out_as_the_agent_leaves_it_out() -> None:
    server = _server(tool_gate=_gate)
    specs = {"staff_report": _spec(), "other": _spec()}

    assert _names(server, _GUEST, service_specs=specs) == [*_OPEN, "other"]


def test_a_listing_the_server_refuses_is_raised(monkeypatch: pytest.MonkeyPatch) -> None:
    server = _server()
    error = JsonRpcError(JsonRpcErrorCode.INVALID_PARAMS, "bad cursor")
    monkeypatch.setattr(server, "list_tools", lambda *_a, **_k: error)

    with pytest.raises(RuntimeError, match="^MCP tools/list failed: bad cursor$"):
        build_tool_catalog(ToolRegistry(), mcp_server=server)
