from __future__ import annotations

import asyncio
import datetime
import json
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from decimal import Decimal
from typing import Annotated, Any

import jsonschema
import pytest
from django.contrib.auth.models import User
from django.core.exceptions import ImproperlyConfigured
from django.db.models import QuerySet
from django_service_specs import (
    DEFAULT_POOL_SEEDS,
    ContextArguments,
    DataclassPresenter,
    DataclassValidator,
    FieldMarking,
    InvalidArguments,
    OutputField,
    OutputPage,
    Parameter,
    Parameters,
    SelectorKind,
    SelectorSpec,
    ServerArguments,
    ServiceSpec,
    UnknownArguments,
    ValidationContext,
    Validator,
    ValueFormatter,
    audience_projection_for_spec,
    raw_values_schema,
    spec_output_schema,
)
from pydantic_ai import ModelRetry, ToolFailed

from django_spec_agents import AgentDeps
from django_spec_agents.policy.audit.null_audit_logger import NullAuditLogger
from django_spec_agents.spec_tools import AgentConventions, SpecToolset
from django_spec_agents.widgets.compiler import CompileStatus, compile_recipe
from django_spec_agents.widgets.recipe import (
    RecipeEvaluator,
    dump_recipe,
    parse_recipe,
    resolve_arguments,
)
from django_spec_agents.widgets.replay_tool_call import replay_tool_call
from django_spec_agents.widgets.types.replay_call import ReplayCall
from django_spec_agents.widgets.types.replay_mode import ReplayMode
from django_spec_agents.widgets.types.replay_result import ReplayResult
from django_spec_agents.widgets.types.replay_status import ReplayStatus
from tests.spec_tools.kernel_specs import RowPresenter, allow
from tests.spec_tools.test_spec_toolset import _input_schema_of, ctx_for
from tests.spec_tools.testapp.models import Widget
from tests.widgets.compiler.utils import RENDERED, Writer, called, chat, draft, user
from tests.widgets.recipe.utils import AT, recipe_of


def _dollars(value: Any) -> str:
    return f"${Decimal(value):,.2f}"


def _day(value: Any) -> str:
    return datetime.date.fromisoformat(value).strftime("%d %b %Y")


MONEY = ValueFormatter(
    _dollars, "string", schema={"description": "US dollars."}, raw_on_request=True
)
DAY = ValueFormatter(_day, "string", raw_on_request=True)
MASK = ValueFormatter(lambda value: f"...{value[-4:]}", "string")


@dataclass
class Line:
    ref: Annotated[str, FieldMarking.handle()]
    net: Annotated[Decimal, FieldMarking(formatter=MONEY)]
    margin: Annotated[Decimal, FieldMarking.hidden()]


@dataclass
class Invoice:
    id: Annotated[int, FieldMarking.handle()]
    customer: str
    amount: Annotated[Decimal, FieldMarking(formatter=MONEY)]
    due: Annotated[datetime.date, FieldMarking(formatter=DAY)]
    iban: Annotated[str, FieldMarking(formatter=MASK)]
    cost: Annotated[Decimal, FieldMarking.hidden()]
    lines: list[Line]


def _invoice(id: int, customer: str, amount: str, due: datetime.date) -> Invoice:
    line = Line(ref=f"line-{id}", net=Decimal(amount), margin=Decimal("1"))
    return Invoice(id, customer, Decimal(amount), due, "GB00123456", Decimal("5"), [line])


INVOICES = [
    _invoice(1, "Blue Harbour", "12345.67", datetime.date(2026, 2, 1)),
    _invoice(2, "Quiet Mills", "900.00", datetime.date(2026, 1, 31)),
]
FORMATTED = {
    "id": 1,
    "customer": "Blue Harbour",
    "amount": "$12,345.67",
    "due": "01 Feb 2026",
    "iban": "...3456",
    "lines": [{"ref": "line-1", "net": "$12,345.67"}],
}
RAW = {
    **FORMATTED,
    "amount": "12345.67",
    "due": "2026-02-01",
    "lines": [{"ref": "line-1", "net": "12345.67"}],
}
LIST = SelectorSpec(
    kind=SelectorKind.LIST,
    selector=lambda: list(INVOICES),
    presenter=DataclassPresenter(Invoice),
    permissions=allow(),
)


def _toolset(spec: Any = LIST, cls: type[SpecToolset] = SpecToolset, **options: Any) -> SpecToolset:
    return cls({"invoices": spec}, descriptions={"invoices": "The invoices."}, **options)


async def _call(toolset: SpecToolset, **arguments: Any) -> Any:
    return await toolset.call_tool("invoices", arguments, ctx_for(User(pk=1)), None)


async def _replay(toolset: SpecToolset, arguments: dict[str, Any]) -> ReplayResult:
    return await replay_tool_call(
        [toolset],
        ReplayCall(toolset.id, "invoices", arguments),
        AgentDeps(user=User(pk=1)),
        mode=ReplayMode.REFRESH,
        audit_logger=NullAuditLogger(),
    )


# --- a widget that computes ---------------------------------------------------


async def test_a_replayed_call_that_asks_for_raw_values_can_be_added_up() -> None:
    replayed = await _replay(_toolset(), {"raw_values": True})

    assert replayed.status is ReplayStatus.OK
    recipe = recipe_of({"/total": "$sum([calls.e.items.$number(amount)])"})
    answers = RecipeEvaluator().evaluate(recipe, {"e": replayed.value}, at=AT)
    assert answers["/total"].value == 13245.67


async def test_a_saved_call_for_raw_values_fails_once_no_formatter_opts_in() -> None:
    spec = replace(LIST, presenter=_MASKED)

    replayed = await _replay(_toolset(spec), {"raw_values": True})

    assert replayed.status is ReplayStatus.FAILED


async def test_a_live_widget_adds_averages_and_sorts_again_at_each_refresh() -> None:
    rows = list(INVOICES)
    toolset = _toolset(replace(LIST, selector=lambda: list(rows)))
    payload = await _call(toolset, raw_values=True)
    data = {
        "title": "Invoices",
        "total": 13245.67,
        "average": 6622.835,
        "byDue": ["Quiet Mills", "Blue Harbour"],
        "byAmount": ["Blue Harbour", "Quiet Mills"],
    }
    amounts = "[calls.c1.items.$number(amount)]"
    writer = Writer(
        draft(
            {
                "/total": f"$sum({amounts})",
                "/average": f"$count({amounts}) > 0 ? $average({amounts}) : 0",
                "/byDue": "[$sort([calls.c1.items], function($l, $r) {$l.due > $r.due}).customer]",
                "/byAmount": "[$sort([calls.c1.items], "
                "function($l, $r) {$number($l.amount) < $number($r.amount)}).customer]",
            }
        )
    )

    compiled = await compile_recipe(
        chat(user("What is owed?"), called("invoices", payload, {"raw_values": True})),
        "render",
        data,
        model=writer.model,
        evaluator=RecipeEvaluator(),
        timezone="UTC",
        toolsets=[toolset],
        deps=AgentDeps(user=User(pk=1)),
        audit_logger=NullAuditLogger(),
    )
    assert compiled.status is CompileStatus.COMPLETE
    assert compiled.frozen == ["/title"]

    saved = parse_recipe(json.loads(json.dumps(dump_recipe(compiled.recipe))))
    rows.append(_invoice(3, "Amber Yard", "1000.03", datetime.date(2025, 12, 31)))
    asked = resolve_arguments(saved, at=RENDERED)["c1"]
    replayed = await _replay(toolset, asked)
    answers = RecipeEvaluator().evaluate(saved, {"c1": replayed.value}, at=RENDERED)

    assert {pointer: outcome.value for pointer, outcome in answers.items()} == {
        "/total": 14245.7,
        "/average": pytest.approx(4748.5666),
        "/byDue": ["Amber Yard", "Quiet Mills", "Blue Harbour"],
        "/byAmount": ["Blue Harbour", "Amber Yard", "Quiet Mills"],
    }


# --- what each call sends -----------------------------------------------------


@pytest.mark.parametrize(
    ("arguments", "row"),
    [({}, FORMATTED), ({"raw_values": None}, FORMATTED), ({"raw_values": False}, FORMATTED)]
    + [({"raw_values": True}, RAW)],
)
async def test_only_a_call_that_asks_drops_the_formatters_that_opted_in(
    arguments: Any, row: Any
) -> None:
    page = await _call(_toolset(), limit=1, **arguments)
    assert json.dumps(page) == json.dumps(
        {"items": [row], "page": 1, "totalPages": 2, "hasNext": True}
    )

    one = replace(LIST, kind=SelectorKind.RETRIEVE, selector=lambda: INVOICES[0])
    assert await _call(_toolset(one), **arguments) == row

    several = _service(
        lambda *, items: INVOICES[:1],
        many=True,
        validator=DataclassValidator(_Asked),
        presenter=DataclassPresenter(Invoice),
    )
    assert await _call(_toolset(several), items=[{}], **arguments) == {"items": [row]}


class _Compiled:
    """A declaration of a project's own, which compiles to the kernel's spec."""

    def __init__(self, spec: Any) -> None:
        self._spec = spec

    def as_kernel_spec(self) -> Any:
        return self._spec


async def test_a_source_that_compiles_to_a_spec_offers_it_too() -> None:
    toolset = _toolset(_Compiled(LIST))

    assert "raw_values" in _input_schema_of(toolset, "invoices")["properties"]
    assert (await _call(toolset, raw_values=True, limit=1))["items"] == [RAW]


async def test_render_output_is_handed_the_projection_the_call_asked_for() -> None:
    handed: list[Any] = []

    class Toolset(SpecToolset):
        def render_output(self, spec: Any, result: Any, **kwargs: Any) -> Any:
            handed.append(kwargs["projection"])
            return super().render_output(spec, result, **kwargs)

    toolset = _toolset(cls=Toolset)
    await _call(toolset)
    await _call(toolset, raw_values=True)

    declared = audience_projection_for_spec(LIST)
    assert handed == [declared, declared.raw()]


# --- what the model is told ---------------------------------------------------


def test_the_schemas_describe_both_calls() -> None:
    toolset = _toolset()
    projection = audience_projection_for_spec(LIST)

    accepted = _input_schema_of(toolset, "invoices")
    assert accepted["properties"]["raw_values"] == raw_values_schema(projection)
    assert list(accepted["properties"]) == ["page", "limit", "raw_values"]
    assert "raw_values" not in accepted.get("required", [])
    returned = toolset._tool_defs["invoices"].return_schema
    assert returned is not None
    assert returned == spec_output_schema(
        LIST,
        paginate=True,
        projection=projection,
        raw_values=True,
        handle_description=AgentConventions().handle_field_description,
    )
    amount = returned["properties"]["items"]["items"]["properties"]["amount"]
    assert len(amount["anyOf"]) == 2


async def test_what_either_call_sends_is_what_the_one_output_schema_describes() -> None:
    toolset = _toolset()
    schema = toolset._tool_defs["invoices"].return_schema
    formatted, raw = [await _call(toolset, raw_values=asked) for asked in (False, True)]

    jsonschema.validate(formatted, schema)
    jsonschema.validate(raw, schema)
    raw["items"][0]["amount"] = 12345.67
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(raw, schema)


_MASKED = RowPresenter(
    OutputField("name", "string"),
    OutputField("iban", "string", marking=FieldMarking(formatter=MASK)),
)


async def test_a_tool_with_no_formatter_that_opted_in_is_offered_nothing() -> None:
    toolset = _toolset(replace(LIST, presenter=_MASKED))

    assert list(_input_schema_of(toolset, "invoices")["properties"]) == ["page", "limit"]
    assert "raw_values" not in (await toolset.get_instructions(ctx_for(User(pk=1))) or "")
    with pytest.raises(ModelRetry, match="raw_values: Unknown argument"):
        await _call(toolset, raw_values=True)


async def test_the_instructions_say_when_to_ask() -> None:
    told = await _toolset().get_instructions(ctx_for(User(pk=1)))

    assert told is not None and "`raw_values`" in told
    line = AgentConventions().raw_values
    assert line is not None
    assert told.endswith(f"\n{line}")
    for said in ("`raw_values`", "add, average, sort or chart", "widget"):
        assert said in line


# --- a malformed value --------------------------------------------------------


@pytest.mark.parametrize("policy", [UnknownArguments.REJECT, UnknownArguments.IGNORE])
@pytest.mark.parametrize("value", ["true", "", 1, 0, [], {}])
async def test_a_malformed_value_is_handed_back_before_the_service_runs(
    policy: UnknownArguments, value: Any
) -> None:
    ran: list[int] = []
    toolset = _toolset(
        replace(LIST, selector=lambda: ran.append(1) or []), unknown_arguments=policy
    )

    with pytest.raises(ModelRetry, match="^raw_values: .*boolean"):
        await _call(toolset, raw_values=value)
    assert ran == []


async def test_an_exception_map_sees_a_malformed_value_as_any_invalid_argument() -> None:
    toolset = _toolset(
        cls=_Asking, exception_map={InvalidArguments: lambda exc: {"told": exc.detail}}
    )
    assert isinstance(toolset, _Asking)

    assert "raw_values" in (await _call(toolset, raw_values="yes"))["told"]
    assert toolset.answers == {"call_seeds": False, "translate_exception": False}


# --- a spec's own argument of the name ----------------------------------------


@dataclass
class _Asked:
    raw_values: bool = False


def _echo(**arguments: Any) -> dict[str, Any]:
    return {"name": json.dumps(arguments), "iban": "GB00123456", "amount": Decimal(1)}


def _service(service: Any, **options: Any) -> ServiceSpec:
    return ServiceSpec(service=service, atomic=False, permissions=allow(), **options)


def _by_read() -> Any:
    return _service(
        lambda *, raw_values: _echo(raw_values=raw_values),
        reads=Parameters.of(Parameter("raw_values", "boolean", required=True)),
    )


def _by_validator() -> Any:
    return _service(
        lambda *, data: _echo(raw_values=data.raw_values), validator=DataclassValidator(_Asked)
    )


class _ToACall(Validator):
    """Declares ``raw_values`` to a call alone, or only where no call is in progress."""

    def __init__(self, declares: bool = True) -> None:
        self._declares = declares

    def parameters(self, *, call_context: dict[str, Any] | None = None) -> Parameters:
        if (call_context is not None) is self._declares:
            return Parameters.of(Parameter("raw_values", "boolean"))
        return Parameters.of()

    def validate(self, arguments: Any, context: ValidationContext) -> dict[str, Any]:
        return dict(arguments)


def _by_call() -> Any:
    return _service(lambda *, data: _echo(**data), validator=_ToACall())


def _by_context() -> Any:
    return _service(
        lambda *, view: _echo(**view),
        context_arguments=ContextArguments(
            parameters=Parameters.of(Parameter("raw_values", "boolean")),
            build=lambda *, arguments: {"view": dict(arguments)},
        ),
    )


_TAKES_IT = [_by_read, _by_validator, _by_call, _by_context]
_OFFERING = RowPresenter(
    OutputField("name", "string"),
    OutputField("amount", "string", marking=FieldMarking(formatter=MONEY)),
)


@pytest.mark.parametrize("build", _TAKES_IT)
def test_a_spec_taking_the_name_is_refused_where_the_tool_offers_it(build: Any) -> None:
    with pytest.raises(ImproperlyConfigured, match="tool 'invoices'.*`raw_values`"):
        _toolset(replace(build(), presenter=_OFFERING))


@pytest.mark.parametrize("build", _TAKES_IT)
async def test_a_spec_taking_the_name_receives_it_where_the_tool_does_not(build: Any) -> None:
    asked: list[bool] = []

    class Toolset(SpecToolset):
        def render_output(self, *args: Any, **kwargs: Any) -> Any:
            asked.append(self.raw_values_requested())
            return super().render_output(*args, **kwargs)

    toolset = _toolset(replace(build(), presenter=_MASKED), Toolset)

    sent = await _call(toolset, raw_values=True)

    assert sent == {"name": '{"raw_values": true}', "iban": "...3456"}
    assert asked == [False]


def _with_fragment(spec: Any, *properties: str) -> Any:
    fragment = {"properties": {name: {"type": "string"} for name in properties}}
    return replace(spec, metadata={"json_schema": {"input": fragment}})


def _by_shape() -> Any:
    return replace(LIST, shapes=Parameters.of(Parameter("raw_values", "boolean")))


def _by_list() -> Any:
    return _service(
        lambda *, raw_values: raw_values,
        many=True,
        many_argument="raw_values",
        validator=DataclassValidator(_Asked),
        presenter=_OFFERING,
    )


def _by_fragment() -> Any:
    return _with_fragment(LIST, "raw_values")


def _by_a_read_its_fragment_leaves_out() -> Any:
    return _with_fragment(replace(_by_read(), presenter=_OFFERING), "note")


def _by_a_call_s_field_its_fragment_leaves_out() -> Any:
    return _with_fragment(replace(_by_call(), presenter=_OFFERING), "note")


@pytest.mark.parametrize(
    "build",
    [
        _by_shape,
        _by_list,
        _by_fragment,
        _by_a_read_its_fragment_leaves_out,
        _by_a_call_s_field_its_fragment_leaves_out,
    ],
)
def test_every_other_place_a_spec_can_name_it_counts(build: Any) -> None:
    with pytest.raises(ImproperlyConfigured, match="tool 'invoices'.*`raw_values`"):
        _toolset(build())


async def test_a_field_no_agent_s_call_takes_does_not_count() -> None:
    spec = _service(
        lambda *, data: _echo(**data), validator=_ToACall(declares=False), presenter=_OFFERING
    )

    sent = await _call(_toolset(spec), raw_values=True)

    assert sent == {"name": "{}", "amount": Decimal(1)}


async def test_a_parameter_only_a_seed_fills_keeps_its_value() -> None:
    seeds = DEFAULT_POOL_SEEDS.extend(raw_values=lambda: "the seed's")
    spec = SelectorSpec(
        kind=SelectorKind.RETRIEVE,
        selector=lambda *, raw_values: _echo(raw_values=raw_values),
        presenter=_OFFERING,
        permissions=allow(),
    )

    sent = await _call(_toolset(spec, pool_seeds=seeds), raw_values=True)

    assert sent == {"name": '{"raw_values": "the seed\'s"}', "amount": Decimal(1)}


# --- beside the arguments the server and the context take ---------------------


async def test_build_never_sees_it() -> None:
    seen: list[dict[str, Any]] = []

    def build(*, arguments: Any) -> dict[str, Any]:
        seen.append(dict(arguments))
        return {"view": arguments["team"]}

    spec = replace(
        LIST,
        selector=lambda *, view: INVOICES[:view],
        context_arguments=ContextArguments(
            parameters=Parameters.of(Parameter("team", "integer", required=True)), build=build
        ),
    )

    result = await _call(_toolset(spec), team=1, raw_values=True)

    assert result["items"] == [RAW]
    assert seen == [{"team": 1}]


async def test_a_server_argument_is_bound_beside_it() -> None:
    spec = replace(
        LIST,
        selector=lambda *, top: INVOICES[:top],
        reads=Parameters.of(Parameter("top", "integer", required=True)),
    )
    server = {"invoices": ServerArguments(values={"top": 1})}

    result = await _call(_toolset(spec, tool_server_arguments=server), raw_values=True)

    assert result["items"] == [RAW]


# --- what an override asks ----------------------------------------------------


class _Totalled(OutputPage):
    """A page whose envelope also says what it was told."""

    def envelope(self, rendered: Any) -> dict[str, Any]:
        return {**super().envelope(rendered), "total": self.total}


class _DocumentedOverride(SpecToolset):
    """The signature the quickstart documents: no ``**kwargs``."""

    def shape_page(self, rows, *, ctx, page, limit, max_page_size):
        shaped = super().shape_page(
            rows, ctx=ctx, page=page, limit=limit, max_page_size=max_page_size
        )
        assert isinstance(rows, QuerySet)
        return _Totalled(
            items=shaped.items, page=shaped.page, limit=shaped.limit, total=shaped.total
        )


@pytest.mark.django_db(transaction=True)
async def test_the_documented_shape_page_override_runs_in_both_modes() -> None:
    row = await Widget.objects.acreate(name="Bolt", price=3)
    priced = RowPresenter(
        OutputField("id", "integer"),
        OutputField("price", "integer", marking=FieldMarking(formatter=MONEY)),
    )
    spec = replace(LIST, selector=lambda: Widget.objects.order_by("pk"), presenter=priced)
    toolset = _toolset(spec, _DocumentedOverride)
    page = {"page": 1, "totalPages": 1, "hasNext": False, "total": 1}

    assert await _call(toolset) == {"items": [{"id": row.pk, "price": "$3.00"}], **page}
    assert await _call(toolset, raw_values=True) == {"items": [{"id": row.pk, "price": 3}], **page}


class _Asking(SpecToolset):
    """Records what ``raw_values_requested`` answers at each seam of a call."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.answers: dict[str, bool] = {}

    def call_seeds(self, **kwargs: Any) -> Any:
        self.answers["call_seeds"] = self.raw_values_requested()
        return super().call_seeds(**kwargs)

    def shape_page(self, rows: Any, **kwargs: Any) -> Any:
        self.answers["shape_page"] = self.raw_values_requested()
        return super().shape_page(rows, **kwargs)

    def render_output(self, *args: Any, **kwargs: Any) -> Any:
        self.answers["render_output"] = self.raw_values_requested()
        return super().render_output(*args, **kwargs)

    def enforce_result_bytes(self, payload: Any, **kwargs: Any) -> Any:
        self.answers["enforce_result_bytes"] = self.raw_values_requested()
        return super().enforce_result_bytes(payload, **kwargs)

    def translate_exception(self, exc: BaseException, **kwargs: Any) -> Any:
        self.answers["translate_exception"] = self.raw_values_requested()
        return super().translate_exception(exc, **kwargs)


@pytest.mark.parametrize("asked", [True, False])
async def test_every_seam_is_told_and_nothing_is_left_after_the_call(asked: bool) -> None:
    toolset = _toolset(cls=_Asking)
    assert isinstance(toolset, _Asking)

    assert toolset.raw_values_requested() is False
    await _call(toolset, raw_values=asked)

    seams = ["call_seeds", "shape_page", "render_output", "enforce_result_bytes"]
    assert toolset.answers == dict.fromkeys(seams, asked)
    assert toolset.raw_values_requested() is False


async def test_a_call_that_fails_leaves_nothing_either() -> None:
    def fail() -> Any:
        raise LookupError("no ledger")

    toolset = _toolset(replace(LIST, selector=fail), _Asking)
    assert isinstance(toolset, _Asking)

    with pytest.raises(LookupError, match="no ledger"):
        await _call(toolset, raw_values=True)

    assert toolset.answers == {"call_seeds": True, "translate_exception": True}
    assert toolset.raw_values_requested() is False


async def test_a_call_abandoned_at_its_deadline_leaves_nothing_either() -> None:
    held = threading.Event()

    def slow() -> Any:
        held.wait(10)
        return []

    toolset = _toolset(replace(LIST, selector=slow), dispatch_timeout=0.05)
    try:
        with pytest.raises(ToolFailed, match="abandoned"):
            await _call(toolset, raw_values=True)
        assert toolset.raw_values_requested() is False
    finally:
        held.set()


@pytest.mark.parametrize("asked", [True, False])
async def test_two_calls_at_the_same_time_are_not_mixed_up(asked: bool) -> None:
    both = threading.Barrier(2, timeout=10)

    class Toolset(SpecToolset):
        def shape_page(self, rows: Any, **kwargs: Any) -> Any:
            both.wait()
            told = self.raw_values_requested()
            both.wait()
            page = super().shape_page(rows, **kwargs)
            return replace(page, total=int(told), include_total=True)

    with ThreadPoolExecutor(2) as executor:
        toolset = _toolset(cls=Toolset, thread_sensitive=False, executor=executor)
        first, second = await asyncio.gather(
            _call(toolset, raw_values=asked, limit=1), _call(toolset, raw_values=not asked, limit=1)
        )

    by_mode = {asked: first, not asked: second}
    assert by_mode[True]["items"] == [RAW] and by_mode[True]["total"] == 1
    assert by_mode[False]["items"] == [FORMATTED] and by_mode[False]["total"] == 0


async def test_a_call_made_inside_another_gives_the_outer_one_back_its_own() -> None:
    answers: list[bool] = []

    class Toolset(SpecToolset):
        def render_output(self, *args: Any, **kwargs: Any) -> Any:
            answers.append(self.raw_values_requested())
            return super().render_output(*args, **kwargs)

        def shape_page(self, rows: Any, *, ctx: Any, **kwargs: Any) -> Any:
            if ctx.run_id == "outer":
                ctx = ctx_for(User(pk=1), run_id="inner")
                self._call_spec_releasing_connections(
                    LIST,
                    User(pk=1),
                    {},
                    ctx=ctx,
                    projection=self._projections["invoices"],
                    label="invoices",
                )
            return super().shape_page(rows, ctx=ctx, **kwargs)

    toolset = _toolset(cls=Toolset)
    ctx = ctx_for(User(pk=1), run_id="outer")
    result = await toolset.call_tool("invoices", {"raw_values": True, "limit": 1}, ctx, None)

    assert answers == [False, True]
    assert result["items"] == [RAW]
