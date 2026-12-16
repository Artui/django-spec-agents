from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from types import SimpleNamespace
from typing import Annotated, Any

import pytest
from django.contrib.auth.models import AnonymousUser
from django.http import HttpRequest
from django_service_specs import (
    Affordance,
    ContextArguments,
    DataclassPresenter,
    FieldMarking,
    Parameter,
    Parameters,
    SelectorKind,
    SelectorSpec,
    ServiceNotFound,
    ServiceSpec,
    Unrestricted,
    ValueFormatter,
)
from django_spec_mcp import MCPServer
from pydantic_ai import ModelRetry
from pydantic_ai.toolsets import AbstractToolset

from django_spec_agents.agent.types.agent_deps import AgentDeps
from django_spec_agents.integrations.build_spec_capability import build_spec_capability
from django_spec_agents.integrations.mcp import MCPToolset
from tests.integrations.helpers import run_context, run_omission_then_correction

_DOLLARS = ValueFormatter(lambda value: f"${Decimal(value):,.2f}", "string", raw_on_request=True)
_MASK = ValueFormatter(lambda value: f"...{value[-4:]}", "string")


@dataclass
class _Invoice:
    id: Annotated[int, FieldMarking.handle()]
    amount: Annotated[Decimal, FieldMarking(formatter=_DOLLARS)]
    iban: Annotated[str, FieldMarking(formatter=_MASK)]


_CALLS: list[str] = []


def _invoice() -> _Invoice:
    _CALLS.append("invoice")
    return _Invoice(1, Decimal("12345.67"), "GB00123456")


def _build(*, arguments: dict[str, Any], **pool: Any) -> dict[str, Any]:
    if arguments["id"] == 404:
        raise ServiceNotFound("No such ledger.")
    return {"view": SimpleNamespace(kwargs={"id": arguments["id"]})}


SPECS = {
    "invoice": SelectorSpec(
        kind=SelectorKind.RETRIEVE,
        selector=_invoice,
        presenter=DataclassPresenter(_Invoice),
        permissions=[Unrestricted()],
    ),
    "ledger": SelectorSpec(
        kind=SelectorKind.RETRIEVE,
        selector=lambda *, ledger: {"ledger": ledger},
        kwargs=lambda view, request: {"ledger": view.kwargs["id"]},
        permissions=[Unrestricted()],
        context_arguments=ContextArguments(
            parameters=Parameters.of(Parameter("id", "integer", required=True)), build=_build
        ),
    ),
}


def _server(specs: dict[str, Any]) -> MCPServer:
    server = MCPServer(name="both")
    for name, spec in specs.items():
        server.register_tool(spec, name=name, description=f"Read the {name}.")
    return server


def _bridge(specs: dict[str, Any]) -> AbstractToolset[Any]:
    request = HttpRequest()
    request.user = AnonymousUser()
    return MCPToolset(_server(specs), request)


def _in_process(specs: dict[str, Any]) -> AbstractToolset[Any]:
    return build_spec_capability(specs).get_toolset()


both_routes = pytest.mark.parametrize("route", [_bridge, _in_process])


async def _call(toolset: AbstractToolset[Any], name: str, **arguments: Any) -> Any:
    ctx = run_context(AgentDeps(user=AnonymousUser()))
    tools = await toolset.get_tools(ctx)
    return await toolset.call_tool(name, arguments, ctx, tools[name])


@pytest.mark.parametrize("name", list(SPECS))
async def test_both_routes_take_the_same_arguments(name: str) -> None:
    ctx = run_context(AgentDeps(user=AnonymousUser()))
    bridged, own = [
        (await route(SPECS).get_tools(ctx))[name].tool_def.parameters_json_schema
        for route in (_bridge, _in_process)
    ]

    assert set(bridged["properties"]) == set(own["properties"])
    assert set(own["properties"]) == {{"invoice": "raw_values", "ledger": "id"}[name]}
    assert bridged.get("required", []) == own.get("required", [])


@both_routes
async def test_a_raw_call_drops_only_the_formatter_that_opted_in(route: Any) -> None:
    formatted = {"id": 1, "amount": "$12,345.67", "iban": "...3456"}

    assert await _call(route(SPECS), "invoice") == formatted
    assert await _call(route(SPECS), "invoice", raw_values=False) == formatted
    raw = await _call(route(SPECS), "invoice", raw_values=True)
    assert raw == {**formatted, "amount": "12345.67"}


@both_routes
async def test_a_malformed_raw_values_is_handed_back_and_nothing_runs(route: Any) -> None:
    _CALLS.clear()

    with pytest.raises(ModelRetry, match="raw_values"):
        await _call(route(SPECS), "invoice", raw_values="yes")
    assert _CALLS == []


@both_routes
async def test_the_spec_reads_the_view_its_arguments_build(route: Any) -> None:
    assert await _call(route(SPECS), "ledger", id=7) == {"ledger": 7}


@both_routes
async def test_a_context_argument_left_out_is_one_retry_then_the_answer(route: Any) -> None:
    retries, returns = await run_omission_then_correction(
        "ledger", {}, {"id": 7}, toolsets=[route(SPECS)]
    )

    assert retries == ["Missing required argument(s): `id`."]
    assert returns == [{"ledger": 7}]


@both_routes
async def test_a_condition_on_the_view_is_asked_at_the_call_not_when_listing(route: Any) -> None:
    open_at_seven = Affordance(
        code="closed", reason="It is closed.", when=lambda view: view.kwargs["id"] == 7
    )
    specs = {
        "close": ServiceSpec(
            service=lambda: {"closed": True},
            atomic=False,
            permissions=[Unrestricted()],
            affordances=[open_at_seven],
            context_arguments=SPECS["ledger"].context_arguments,
        )
    }

    assert await _call(route(specs), "close", id=7) == {"closed": True}
    with pytest.raises(Exception, match="It is closed"):
        await _call(route(specs), "close", id=8)


async def test_both_routes_answer_a_row_build_cannot_find_alike() -> None:
    answers = []
    for route in (_bridge, _in_process):
        with pytest.raises(Exception) as caught:
            await _call(route(SPECS), "ledger", id=404)
        answers.append((type(caught.value), str(caught.value)))
    assert answers[0] == answers[1]
