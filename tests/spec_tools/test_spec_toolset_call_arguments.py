from __future__ import annotations

import threading
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import pytest
from asgiref.sync import async_to_sync
from django_service_specs import (
    Affordance,
    Parameter,
    Parameters,
    SelectorKind,
    SelectorSpec,
    ServerArguments,
    ServiceError,
    ServiceSpec,
)
from pydantic_ai import Agent, ToolFailed
from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart, ToolReturnPart
from pydantic_ai.models.function import FunctionModel

from django_spec_agents import AgentDeps
from django_spec_agents.spec_tools import SpecToolset
from tests.spec_tools.kernel_specs import allow
from tests.spec_tools.test_spec_toolset import ctx_for


def orders(*, project: int, status: str = "open", tenant: str = "") -> list[dict[str, Any]]:
    """List the orders."""
    return [{"project": project, "status": status}]


def refuse(*, order: str) -> None:
    """Refuse the order."""
    raise ServiceError(f"{order} is closed")


ORDERS = SelectorSpec(
    kind=SelectorKind.LIST,
    selector=orders,
    reads=Parameters.of(
        Parameter("project", "integer"), Parameter("status", "string", default="open")
    ),
    permissions=allow(),
)
REFUSE = ServiceSpec(
    service=refuse,
    reads=Parameters.of(Parameter("order", "string", required=True)),
    permissions=allow(),
    atomic=False,
)


class _Told(SpecToolset):
    """Keeps what ``call_arguments`` answers in each method that runs in a call or a listing."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        self.told: list[tuple[str, Mapping[str, Any] | None]] = []
        super().__init__(*args, docstring_descriptions=True, **kwargs)

    def _note(self, method: str) -> None:
        self.told.append((method, self.call_arguments()))

    async def is_tool_listed(self, name: str, ctx: Any) -> bool:
        self._note("is_tool_listed")
        return True

    def call_seeds(self, *, ctx: Any, tool_name: str) -> Any:
        self._note("call_seeds")
        return {"tenant": lambda: "acme"}

    def translate_exception(self, exc: BaseException, *, ctx: Any) -> Any:
        self._note("translate_exception")
        return super().translate_exception(exc, ctx=ctx)

    def shape_page(self, rows: Any, **kwargs: Any) -> Any:
        self._note("shape_page")
        return super().shape_page(rows, **kwargs)

    def render_output(self, *args: Any, **kwargs: Any) -> Any:
        self._note("render_output")
        return super().render_output(*args, **kwargs)

    def enforce_result_bytes(self, *args: Any, **kwargs: Any) -> Any:
        self._note("enforce_result_bytes")
        return super().enforce_result_bytes(*args, **kwargs)


async def test_the_arguments_are_what_the_caller_sent() -> None:
    """Not the bound project, the default status or the seeded tenant; the paging stays."""
    toolset = _Told(
        {"orders": ORDERS}, tool_server_arguments={"orders": ServerArguments(values={"project": 7})}
    )
    sent = {"project": 666, "limit": 5}

    page = await toolset.call_tool("orders", sent, ctx_for(), None)

    assert page["items"] == [{"project": 7, "status": "open"}]
    assert toolset.told == [
        (method, {"project": 666, "limit": 5})
        for method in ("call_seeds", "shape_page", "render_output", "enforce_result_bytes")
    ]
    assert toolset.call_arguments() is None


async def test_the_arguments_are_read_only() -> None:
    class Writes(_Told):
        def call_seeds(self, *, ctx: Any, tool_name: str) -> Any:
            self.call_arguments()["project"] = 1  # ty: ignore[invalid-assignment]
            return {}

    with pytest.raises(TypeError, match="does not support item assignment"):
        await Writes({"orders": ORDERS}).call_tool("orders", {"project": 7}, ctx_for(), None)


async def test_translate_exception_reads_the_arguments() -> None:
    toolset = _Told({"refuse": REFUSE})

    with pytest.raises(ToolFailed, match="A1 is closed"):
        await toolset.call_tool("refuse", {"order": "A1"}, ctx_for(), None)

    assert toolset.told[-1] == ("translate_exception", {"order": "A1"})
    assert toolset.call_arguments() is None


async def test_an_exception_map_handler_reads_the_arguments() -> None:
    toolset = SpecToolset(
        {"refuse": REFUSE},
        docstring_descriptions=True,
        exception_map={ServiceError: lambda exc: {"refused": dict(toolset.call_arguments() or {})}},
    )

    answer = await toolset.call_tool("refuse", {"order": "A1"}, ctx_for(), None)

    assert answer == {"refused": {"order": "A1"}}


async def test_parallel_calls_of_one_step_each_read_their_own_arguments() -> None:
    both = threading.Barrier(2, timeout=10)

    def handler(exc: BaseException) -> Any:
        both.wait()
        told = dict(toolset.call_arguments() or {})
        both.wait()
        return {"exc": str(exc), "told": told}

    def model(messages: Any, info: Any) -> ModelResponse:
        if len(messages) > 1:
            return ModelResponse(parts=[TextPart("done")])
        return ModelResponse(
            parts=[ToolCallPart("refuse", {"order": order}, order) for order in ("A1", "B2")]
        )

    with ThreadPoolExecutor(2) as executor:
        toolset = SpecToolset(
            {"refuse": REFUSE},
            docstring_descriptions=True,
            exception_map={ServiceError: handler},
            thread_sensitive=False,
            executor=executor,
        )
        agent = Agent(FunctionModel(model), deps_type=AgentDeps, toolsets=[toolset])
        result = await agent.run("go", deps=AgentDeps(user=None))

    returned = {
        part.tool_call_id: part.content
        for message in result.all_messages()
        for part in message.parts
        if isinstance(part, ToolReturnPart)
    }
    assert returned == {
        order: {"exc": f"{order} is closed", "told": {"order": order}} for order in ("A1", "B2")
    }


async def _list(toolset: SpecToolset) -> None:
    await toolset.get_tools(ctx_for())
    await toolset.get_instructions(ctx_for())


async def test_there_are_no_arguments_while_the_catalog_is_listed() -> None:
    """Also where a call lists it, as a service that runs an agent of its own does."""

    def nested() -> dict[str, Any]:
        """List the tools from inside a call."""
        async_to_sync(_list)(toolset)
        return {}

    condition = Affordance(code="closed", reason="Closed.", when=lambda: True)
    toolset = _Told(
        {
            "nested": ServiceSpec(
                service=nested, affordances=[condition], permissions=allow(), atomic=False
            )
        }
    )
    listing = [("call_seeds", None), ("is_tool_listed", None), ("call_seeds", None)]

    await _list(toolset)
    assert toolset.told == listing

    toolset.told.clear()
    await toolset.call_tool("nested", {}, ctx_for(), None)
    assert toolset.told == [
        ("call_seeds", {}),
        *listing,
        ("render_output", {}),
        ("enforce_result_bytes", {}),
    ]
