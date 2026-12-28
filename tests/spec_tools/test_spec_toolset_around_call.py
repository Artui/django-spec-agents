from __future__ import annotations

import threading
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any

import pytest
from asgiref.sync import sync_to_async
from django.contrib.auth.models import User
from django.core.exceptions import ImproperlyConfigured
from django.db import connection, transaction
from django_service_specs import (
    ActingFor,
    Affordance,
    Impersonating,
    InvalidArguments,
    NotPermitted,
    OutputField,
    Parameter,
    Parameters,
    PermissionCheck,
    SelectorKind,
    SelectorSpec,
    ServiceError,
    ServiceSpec,
)
from pydantic_ai import ModelRetry, ToolFailed

from django_spec_agents.spec_tools import SpecToolset
from tests.spec_tools.kernel_specs import RowPresenter, allow
from tests.spec_tools.test_spec_toolset import ctx_for
from tests.spec_tools.testapp.models import Widget


class Closed(ServiceError):
    """A refusal of the project's own."""


def make(*, name: str, outcome: str = "ok") -> dict[str, str]:
    """Make a widget, then fail as asked."""
    Widget.objects.create(name=name)
    if outcome == "refused":
        raise Closed("The books are closed.")
    return {"name": name * (1000 if outcome == "large" else 1)}


MAKE = ServiceSpec(
    service=make,
    reads=Parameters.of(
        Parameter("name", "string", required=True), Parameter("outcome", "string", default="ok")
    ),
    permissions=allow(),
    atomic=False,
)


class _Around(SpecToolset):
    """Runs each call in a transaction, and keeps the exception it saw end it."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        self.seen: list[BaseException | None] = []
        self.entered: list[str] = []
        super().__init__(*args, docstring_descriptions=True, **kwargs)

    @contextmanager
    def around_call(self, *, ctx: Any, tool_name: str) -> Iterator[None]:
        self.entered.append(tool_name)
        try:
            with transaction.atomic():
                yield
        except BaseException as exc:
            self.seen.append(exc)
            raise
        self.seen.append(None)


async def _call(toolset: SpecToolset, tool: str = "make", /, **arguments: Any) -> Any:
    return await toolset.call_tool(tool, arguments, ctx_for(), None)


async def _names() -> list[str]:
    return [widget.name async for widget in Widget.objects.all()]


# --- a transaction ------------------------------------------------------------


@pytest.mark.django_db(transaction=True)
async def test_a_transaction_commits_when_the_call_answers() -> None:
    toolset = _Around({"make": MAKE})

    assert await _call(toolset, name="a") == {"name": "a"}

    assert await _names() == ["a"]
    assert toolset.entered == ["make"]
    assert toolset.seen == [None]


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("answered", [False, True], ids=["refused", "answered"])
async def test_a_transaction_rolls_back_when_the_service_raises(answered: bool) -> None:
    handlers = {Closed: lambda exc: {"told": str(exc)}} if answered else {}
    without = SpecToolset({"make": MAKE}, docstring_descriptions=True, exception_map=handlers)
    toolset = _Around({"make": MAKE}, exception_map=handlers)

    for served, name in ((without, "outside"), (toolset, "inside")):
        if answered:
            assert await _call(served, name=name, outcome="refused") == {
                "told": "The books are closed."
            }
        else:
            with pytest.raises(ToolFailed, match=r"^The books are closed\.$"):
                await _call(served, name=name, outcome="refused")

    assert await _names() == ["outside"]
    assert [type(exc) for exc in toolset.seen] == [Closed]


@pytest.mark.django_db(transaction=True)
async def test_a_write_whose_result_is_too_large_is_rolled_back() -> None:
    toolset = _Around({"make": MAKE}, max_result_bytes=500)

    with pytest.raises(ToolFailed, match="over the 500 byte ceiling"):
        await _call(toolset, name="a", outcome="large")

    assert await _names() == []


@pytest.mark.django_db(transaction=True)
async def test_a_call_past_its_deadline_still_ends_what_is_held() -> None:
    waiting, ended = threading.Event(), threading.Event()

    def slow() -> dict[str, str]:
        """Make a widget, slowly."""
        waiting.wait(10)
        Widget.objects.create(name="late")
        return {}

    class Around(_Around):
        @contextmanager
        def around_call(self, *, ctx: Any, tool_name: str) -> Iterator[None]:
            with super().around_call(ctx=ctx, tool_name=tool_name):
                yield
            ended.set()

    toolset = Around(
        {"slow": ServiceSpec(service=slow, permissions=allow(), atomic=False)},
        dispatch_timeout=0.05,
    )
    try:
        with pytest.raises(ToolFailed, match="abandoned"):
            await _call(toolset, "slow")
        assert toolset.seen == []
    finally:
        waiting.set()
    assert await sync_to_async(ended.wait, thread_sensitive=False)(10)
    assert await _names() == ["late"]


@pytest.mark.django_db(transaction=True)
def test_the_connection_is_open_until_around_call_has_ended() -> None:
    open_at_the_end: list[bool] = []

    class Around(SpecToolset):
        @contextmanager
        def around_call(self, *, ctx: Any, tool_name: str) -> Iterator[None]:
            yield
            open_at_the_end.append(connection.connection is not None)

    toolset = Around({"make": MAKE}, docstring_descriptions=True)

    def call_in_a_fresh_thread() -> bool:
        toolset._call_spec_releasing_connections(
            MAKE,
            None,
            {"name": "a"},
            ctx=ctx_for(),
            projection=toolset._projections["make"],
            label="make",
        )
        return connection.connection is not None

    with ThreadPoolExecutor(1) as executor:
        assert executor.submit(call_in_a_fresh_thread).result() is False
    assert open_at_the_end == [True]


# --- what runs inside it ------------------------------------------------------


@dataclass
class _Trace:
    held: bool = False
    steps: list[tuple[str, bool]] = field(default_factory=list)
    threads: set[int] = field(default_factory=set)

    def note(self, step: str) -> None:
        self.steps.append((step, self.held))
        self.threads.add(threading.get_ident())


class _Rows(list):
    """Rows whose slice is counted as the query a lazy queryset makes."""

    def __init__(self, rows: list[Any], trace: _Trace) -> None:
        super().__init__(rows)
        self._trace = trace

    def __getitem__(self, key: Any) -> Any:
        self._trace.note("query")
        return super().__getitem__(key)


class _Noted(SpecToolset):
    def __init__(self, *args: Any, trace: _Trace, **kwargs: Any) -> None:
        self.trace = trace
        super().__init__(*args, docstring_descriptions=True, **kwargs)

    @contextmanager
    def around_call(self, *, ctx: Any, tool_name: str) -> Iterator[None]:
        self.trace.held = True
        self.trace.note("around_call")
        try:
            yield
        finally:
            self.trace.held = False

    def call_seeds(self, **kwargs: Any) -> Any:
        self.trace.note("call_seeds")
        return super().call_seeds(**kwargs)

    def translate_exception(self, exc: BaseException, *, ctx: Any) -> Any:
        self.trace.note("translate_exception")
        return super().translate_exception(exc, ctx=ctx)

    def shape_page(self, rows: Any, **kwargs: Any) -> Any:
        self.trace.note("shape_page")
        return super().shape_page(rows, **kwargs)

    def render_output(self, *args: Any, **kwargs: Any) -> Any:
        self.trace.note("render_output")
        return super().render_output(*args, **kwargs)

    def enforce_result_bytes(self, *args: Any, **kwargs: Any) -> Any:
        self.trace.note("enforce_result_bytes")
        return super().enforce_result_bytes(*args, **kwargs)


def _noted(**specs: Any) -> tuple[_Noted, _Trace]:
    trace = _Trace()

    class Asked(PermissionCheck):
        def has_permission(self, principal: Any, spec: Any) -> bool:
            trace.note("permission")
            return True

    def rows() -> Any:
        """List the rows."""
        trace.note("selector")
        return _Rows([{"id": 1}], trace)

    def refused() -> None:
        """Refuse."""
        trace.note("service")
        raise Closed("No.")

    def is_open() -> bool:
        trace.note("condition")
        return True

    condition = Affordance(code="closed", reason="Closed.", when=is_open)
    return _Noted(
        {
            "rows": SelectorSpec(kind=SelectorKind.LIST, selector=rows, permissions=[Asked()]),
            "refused": ServiceSpec(
                service=refused, permissions=allow(), affordances=[condition], atomic=False
            ),
        },
        trace=trace,
    ), trace


async def test_every_step_of_a_call_runs_inside_around_call() -> None:
    toolset, trace = _noted()

    await _call(toolset, "rows")

    steps = [step for step, _ in trace.steps]
    assert steps[:2] == ["around_call", "call_seeds"]
    assert steps[-1] == "enforce_result_bytes"
    assert {"permission", "selector", "shape_page", "query", "render_output"} < set(steps)
    assert all(held for _, held in trace.steps)
    assert len(trace.threads) == 1 and threading.get_ident() not in trace.threads


async def test_translate_exception_is_asked_once_around_call_has_ended() -> None:
    toolset, trace = _noted()

    with pytest.raises(ToolFailed, match=r"^No\.$"):
        await _call(toolset, "refused")

    assert ("service", True) in trace.steps
    assert trace.steps[-1] == ("translate_exception", False)


async def test_a_listing_does_not_enter_around_call() -> None:
    toolset, trace = _noted()

    await toolset.get_tools(ctx_for())
    await toolset.get_instructions(ctx_for())

    assert trace.steps == [("call_seeds", False), ("condition", False)] * 2


async def test_a_call_refused_as_impersonated_does_not_enter_around_call() -> None:
    toolset, trace = _noted()
    staff, customer = User(pk=1, username="staff"), User(pk=2, username="customer")
    principal = Impersonating(subject=customer, actor=staff)
    deps = SimpleNamespace(user=staff, principal=principal, call_context={})
    spec = toolset.specs["refused"]
    assert isinstance(spec, ServiceSpec) and not isinstance(principal, ActingFor)

    guarded = _Noted(
        {
            "refused": ServiceSpec(
                service=spec.service, permissions=allow(), atomic=False, allow_impersonation=False
            )
        },
        trace=trace,
    )
    with pytest.raises(NotPermitted):
        await guarded.call_tool("refused", {}, ctx_for(deps=deps), None)

    assert trace.steps == [("translate_exception", False)]


# --- its own exceptions -------------------------------------------------------


class _Raises(SpecToolset):
    """Raises ``error`` on the way in, or on the way out."""

    def __init__(self, *args: Any, error: Exception, late: bool, **kwargs: Any) -> None:
        self._error, self._late = error, late
        super().__init__(*args, docstring_descriptions=True, **kwargs)

    @contextmanager
    def around_call(self, *, ctx: Any, tool_name: str) -> Iterator[None]:
        if not self._late:
            raise self._error
        yield
        raise self._error


def _ok() -> dict[str, bool]:
    """Answer."""
    return {"ok": True}


OK = ServiceSpec(service=_ok, permissions=allow(), atomic=False)


@pytest.mark.parametrize("late", [False, True], ids=["on the way in", "on the way out"])
async def test_an_exception_of_its_own_is_translated(late: bool) -> None:
    mapped = _Raises(
        {"ok": OK}, error=KeyError("tenant"), late=late, exception_map={KeyError: lambda exc: "no"}
    )
    refused = _Raises({"ok": OK}, error=Closed("No tenant."), late=late)

    assert await _call(mapped, "ok") == "no"
    with pytest.raises(ToolFailed, match=r"^No tenant\.$"):
        await _call(refused, "ok")


@pytest.mark.parametrize(
    ("name", "arguments", "raised"),
    [("row", {}, ToolFailed), ("shaped", {"fields": "nope"}, InvalidArguments)],
    ids=["for the toolset's refusal", "for a value the presenter rejects"],
)
async def test_an_exception_it_raises_instead_is_the_one_translated(
    name: str, arguments: dict[str, Any], raised: type[Exception]
) -> None:
    class Around(SpecToolset):
        @contextmanager
        def around_call(self, *, ctx: Any, tool_name: str) -> Iterator[None]:
            try:
                yield
            except raised as exc:
                raise Closed("Gone.") from exc

    specs = _specs()
    toolset = Around(specs, descriptions=dict.fromkeys(specs, "A tool."))

    with pytest.raises(ToolFailed, match=r"^Gone\.$"):
        await _call(toolset, name, **arguments)


async def test_swallowing_the_exception_is_refused() -> None:
    class Swallows(SpecToolset):
        def around_call(self, *, ctx: Any, tool_name: str) -> Any:
            return suppress(Closed)

    def refused() -> None:
        """Refuse."""
        raise Closed("No.")

    toolset = Swallows(
        {"refused": ServiceSpec(service=refused, permissions=allow(), atomic=False)},
        docstring_descriptions=True,
        exception_map={Exception: lambda exc: "answered"},
    )

    with pytest.raises(
        ImproperlyConfigured, match="tool 'refused': around_call swallowed"
    ) as raised:
        await _call(toolset, "refused")
    assert isinstance(raised.value.__cause__, Closed)


# --- who answers what, unchanged ----------------------------------------------


def _rejecting(shapes: Any) -> None:
    raise InvalidArguments({"fields": ["Unknown field."]})


def _specs() -> dict[str, Any]:
    fields = Parameters.of(Parameter("fields", "string"))
    presenter = RowPresenter(OutputField("id", "integer"), refuse=_rejecting)
    return {
        "make": MAKE,
        "row": SelectorSpec(kind=SelectorKind.RETRIEVE, selector=lambda: None, permissions=allow()),
        "rows": SelectorSpec(
            kind=SelectorKind.LIST, selector=lambda: [{"id": 1}], permissions=allow()
        ),
        "shaped": SelectorSpec(
            kind=SelectorKind.RETRIEVE,
            selector=lambda: {"id": 1},
            presenter=presenter,
            shapes=fields,
            permissions=allow(),
        ),
        "large": ServiceSpec(service=lambda: "x" * 900, permissions=allow(), atomic=False),
    }


def _answering(**kwargs: Any) -> SpecToolset:
    specs = _specs()
    return SpecToolset(
        specs, descriptions=dict.fromkeys(specs, "A tool."), max_result_bytes=500, **kwargs
    )


@pytest.mark.parametrize(
    ("name", "arguments", "error", "message"),
    [
        ("make", {}, ModelRetry, "Missing required"),
        ("rows", {"limit": "x"}, ModelRetry, "limit"),
        ("row", {}, ToolFailed, "^not found$"),
        ("large", {}, ToolFailed, "over the 500 byte ceiling"),
    ],
)
async def test_the_toolset_s_own_refusals_are_not_translated(
    name: str, arguments: dict[str, Any], error: type[Exception], message: str
) -> None:
    toolset = _answering(exception_map={Exception: lambda exc: "answered"})

    with pytest.raises(error, match=message):
        await _call(toolset, name, **arguments)


async def test_what_call_seeds_raises_is_not_translated() -> None:
    refused, handled = Closed("No tenant for this run."), []

    class _Unseeded(SpecToolset):
        def call_seeds(self, *, ctx: Any, tool_name: str) -> dict[str, Any]:
            raise refused

    toolset = _Unseeded(
        {"make": MAKE},
        descriptions={"make": "A tool."},
        exception_map={ServiceError: handled.append},
    )

    with pytest.raises(Closed) as raised:
        await _call(toolset, "make", name="a")

    assert raised.value is refused
    assert handled == []


async def test_a_value_the_presenter_rejects_is_translated_or_retried() -> None:
    mapped = _answering(exception_map={InvalidArguments: lambda exc: "answered"})

    assert await _call(mapped, "shaped", fields="nope") == "answered"
    with pytest.raises(ModelRetry, match="`fields` was rejected while rendering"):
        await _call(_answering(), "shaped", fields="nope")
    with pytest.raises(InvalidArguments):
        await _call(_answering(), "shaped")
