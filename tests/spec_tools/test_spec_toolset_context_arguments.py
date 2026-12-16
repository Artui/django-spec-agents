from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest
from django.contrib.auth.models import User
from django.core.exceptions import ImproperlyConfigured, PermissionDenied
from django.http import Http404
from django_service_specs import (
    DEFAULT_POOL_SEEDS,
    Affordance,
    ContextArguments,
    NotPermitted,
    Parameter,
    Parameters,
    PermissionCheck,
    SelectorKind,
    SelectorSpec,
    ServerArguments,
    ServiceSpec,
)
from pydantic_ai import Agent, ModelRetry, RunContext
from pydantic_ai.exceptions import ToolFailed
from pydantic_ai.messages import ModelResponse, ToolCallPart
from pydantic_ai.models.function import FunctionModel

from django_spec_agents import AgentDeps
from django_spec_agents.policy.audit.null_audit_logger import NullAuditLogger
from django_spec_agents.spec_tools import AgentConventions, SpecCapability, SpecToolset
from django_spec_agents.testing import tool_calling_model
from django_spec_agents.widgets.actions.bind_actions import bind_actions
from django_spec_agents.widgets.actions.run_widget_action import run_widget_action
from django_spec_agents.widgets.actions.types.action_status import ActionStatus
from django_spec_agents.widgets.compiler import CompileStatus, compile_recipe
from django_spec_agents.widgets.recipe import RecipeEvaluator
from django_spec_agents.widgets.replay_tool_call import replay_tool_call
from django_spec_agents.widgets.types.replay_call import ReplayCall
from django_spec_agents.widgets.types.replay_mode import ReplayMode
from django_spec_agents.widgets.types.replay_result import ReplayResult
from django_spec_agents.widgets.types.replay_status import ReplayStatus
from django_spec_agents.widgets.types.widget_scope import WidgetScope
from tests.spec_tools.kernel_specs import allow, widget_presenter
from tests.spec_tools.test_spec_toolset import _input_schema_of, _tool_return, ctx_for
from tests.spec_tools.testapp.models import Widget
from tests.widgets.actions.utils import button, surface, widget
from tests.widgets.compiler.utils import Writer, called, chat, draft, user


class _SeesTheView(PermissionCheck):
    """Admits a call whose view names a row, as a check written for HTTP reads it."""

    def has_permission(self, principal: Any, spec: Any, *, view: Any) -> bool:
        return view.kwargs["id"] > 0


def _row_id(*, view: Any) -> dict[str, Any]:
    return {"pk": view.kwargs["id"]}


def _widget(*, pk: int) -> Any:
    return Widget.objects.filter(pk=pk).first()


def _widgets(*, pk: int) -> Any:
    return Widget.objects.filter(pk=pk)


def _build_view(*, arguments: Any) -> dict[str, Any]:
    return {"view": SimpleNamespace(kwargs=dict(arguments))}


def _asking(build: Any = _build_view, *names: str) -> ContextArguments:
    """Required integers, ``id`` unless ``names`` says otherwise, handed to ``build``."""
    return ContextArguments(
        parameters=Parameters.of(
            *(Parameter(name, "integer", required=True) for name in names or ("id",))
        ),
        build=build,
    )


_READ = SelectorSpec(
    kind=SelectorKind.RETRIEVE,
    selector=_widget,
    kwargs=_row_id,
    presenter=widget_presenter(),
    permissions=[_SeesTheView()],
)
_LIST = replace(_READ, kind=SelectorKind.LIST, selector=_widgets)


def _toolset(spec: Any, cls: type[SpecToolset] = SpecToolset, **options: Any) -> SpecToolset:
    return cls({"widget": spec}, descriptions={"widget": "A widget."}, **options)


async def _call(toolset: SpecToolset, user: Any = None, **arguments: Any) -> Any:
    return await toolset.call_tool("widget", arguments, ctx_for(user or User(pk=1)), None)


# --- a call -------------------------------------------------------------------


@pytest.mark.django_db(transaction=True)
async def test_an_agent_s_call_reads_the_row_the_model_named() -> None:
    await Widget.objects.acreate(name="Other")
    row = await Widget.objects.acreate(name="Bolt", price=3)
    agent = Agent(
        tool_calling_model("widget", {"id": row.pk}),
        deps_type=AgentDeps,
        capabilities=[
            SpecCapability(
                {"widget": replace(_READ, context_arguments=_asking())},
                descriptions={"widget": "A widget."},
            )
        ],
    )

    result = await agent.run("go", deps=AgentDeps(user=User(pk=1)))

    assert _tool_return(result).content == {"id": row.pk, "name": "Bolt", "price": 3}


@pytest.mark.django_db(transaction=True)
async def test_a_list_pages_the_rows_of_the_scope_the_model_named() -> None:
    row = await Widget.objects.acreate(name="Bolt", price=3)
    toolset = _toolset(replace(_LIST, context_arguments=_asking()))

    result = await _call(toolset, id=row.pk, page=1, limit=5)

    assert result["items"] == [{"id": row.pk, "name": "Bolt", "price": 3}]


async def test_a_service_reads_the_request_and_the_view_build_answered() -> None:
    def serve(*, request: Any, view: Any) -> dict[str, Any]:
        return {"request": request, "id": view.kwargs["id"]}

    spec = ServiceSpec(
        service=serve,
        permissions=allow(),
        atomic=False,
        context_arguments=_asking(
            lambda *, arguments: {**_build_view(arguments=arguments), "request": "built"}
        ),
    )

    assert await _call(_toolset(spec), id=4) == {"request": "built", "id": 4}


async def test_the_run_s_own_context_is_left_as_it_was() -> None:
    carried = {"view": "the run's"}
    spec = ServiceSpec(
        service=lambda *, view: {"id": view.kwargs["id"]},
        permissions=allow(),
        atomic=False,
        context_arguments=_asking(),
    )
    deps = AgentDeps(user=User(pk=1), call_context=carried)

    await _toolset(spec).call_tool("widget", {"id": 4}, ctx_for(deps=deps), None)

    assert carried == {"view": "the run's"}


async def test_a_view_call_seeds_returns_outranks_the_built_one() -> None:
    class Toolset(SpecToolset):
        def call_seeds(self, *, ctx: RunContext[Any], tool_name: str) -> dict[str, Any]:
            return {"view": lambda: SimpleNamespace(kwargs={"id": 9})}

    spec = ServiceSpec(
        service=lambda *, view: {"id": view.kwargs["id"]},
        permissions=allow(),
        atomic=False,
        context_arguments=_asking(),
    )

    assert await _call(_toolset(spec, Toolset), id=4) == {"id": 9}


# --- what the model is told ---------------------------------------------------


def test_the_schema_asks_for_the_context_arguments() -> None:
    schema = _input_schema_of(_toolset(replace(_LIST, context_arguments=_asking())), "widget")

    assert schema["required"] == ["id"]
    assert schema["properties"]["id"] == {"type": "integer"}


@pytest.mark.parametrize(
    ("arguments", "told"), [({}, "Send `id` too."), ({"id": None}, "id: This field is required.")]
)
async def test_a_missing_one_is_handed_back_as_a_missing_argument(
    arguments: Any, told: str
) -> None:
    toolset = _toolset(
        replace(_READ, context_arguments=_asking()),
        conventions=AgentConventions(missing_arguments="Send {names} too."),
    )

    with pytest.raises(ModelRetry, match=told):
        await _call(toolset, **arguments)


async def test_a_default_fills_one_left_out() -> None:
    spec = ServiceSpec(
        service=lambda *, view: {"id": view.kwargs["id"]},
        permissions=allow(),
        atomic=False,
        context_arguments=ContextArguments(
            parameters=Parameters.of(Parameter("id", "integer", default=6)), build=_build_view
        ),
    )

    assert await _call(_toolset(spec)) == {"id": 6}
    assert await _call(_toolset(spec), id=None) == {"id": 6}


async def test_a_listing_resolves_no_seed_against_a_context_nobody_built() -> None:
    spec = ServiceSpec(
        service=lambda *, row: {"row": row},
        permissions=allow(),
        atomic=False,
        context_arguments=_asking(),
        affordances=[
            Affordance(code="staff", reason="Staff only.", when=lambda *, user: user.is_staff)
        ],
    )
    toolset = _toolset(
        spec, pool_seeds=DEFAULT_POOL_SEEDS.extend(row=lambda view: view.kwargs["id"])
    )

    told = await toolset.get_instructions(ctx_for(User(pk=1)))

    assert told is not None and "Staff only." in told
    assert await _call(toolset, User(pk=1, is_staff=True), id=4) == {"row": 4}


def _in_group_four(**pool: Any) -> bool:
    return pool["view"].kwargs["id"] == 4


def _has_a_view(*, user: Any, **pool: Any) -> bool:
    return pool.get("view") is not None and pool["view"].kwargs["id"] == 4


def _is_staff(*, user: Any) -> bool:
    return user.is_staff


def _conditioned(*conditions: Any, **options: Any) -> ServiceSpec:
    return ServiceSpec(
        service=lambda *, view: {"id": view.kwargs["id"]},
        permissions=allow(),
        atomic=False,
        affordances=[
            Affordance(code=when.__name__, reason=f"{when.__name__}.", when=when)
            for when in conditions
        ],
        **options,
    )


@pytest.mark.parametrize("condition", [_in_group_four, _has_a_view])
async def test_a_condition_taking_the_whole_pool_is_asked_only_at_the_call(condition: Any) -> None:
    toolset = _toolset(_conditioned(condition, context_arguments=_asking()))
    ctx = ctx_for(User(pk=1))

    assert list(await toolset.get_tools(ctx)) == ["widget"]
    assert condition.__name__ not in (await toolset.get_instructions(ctx) or "")
    replayed = [
        await replay_tool_call(
            [toolset],
            ReplayCall(toolset.id, "widget", {"id": row}),
            AgentDeps(user=User(pk=1)),
            mode=ReplayMode.ACTION,
            consent=True,
            audit_logger=NullAuditLogger(),
        )
        for row in (4, 5)
    ]
    assert replayed[0] == ReplayResult(ReplayStatus.OK, {"id": 4})
    assert replayed[1].status is not ReplayStatus.OK


@pytest.mark.parametrize("condition", [_in_group_four, _has_a_view])
async def test_a_widget_is_saved_beside_such_a_condition_and_its_button_is_bound(
    condition: Any,
) -> None:
    toolset = SpecToolset(
        {
            "close": _conditioned(condition, context_arguments=_asking()),
            "total": SelectorSpec(
                kind=SelectorKind.RETRIEVE, selector=lambda: {"total": 41}, permissions=allow()
            ),
        },
        descriptions={"close": "Close a row.", "total": "The total."},
    )
    run: dict[str, Any] = {
        "toolsets": [toolset],
        "deps": AgentDeps(user=User(pk=1)),
        "audit_logger": NullAuditLogger(),
    }
    proposal = {
        "action": "mark_paid",
        "tool": "close",
        "fixed": [],
        "context": [{"argument": "id", "key": "row"}],
    }

    compiled = await compile_recipe(
        chat(user("Draw"), called("total", {"total": 41})),
        "render",
        {"total": 41},
        model=Writer(draft({"/total": "calls.c1.total"})).model,
        evaluator=RecipeEvaluator(),
        timezone="UTC",
        **run,
    )
    bound = await bind_actions(
        surface(button(context={"row": 4})),
        action_tools=["close"],
        scope=WidgetScope.PERSONAL,
        model=FunctionModel(
            lambda *_: ModelResponse([ToolCallPart("bind_actions", {"actions": [proposal]})])
        ),
        **run,
    )

    assert compiled.status is CompileStatus.COMPLETE
    assert [call.tool for call in compiled.recipe.calls] == ["total"]
    assert list(bound.actions) == ["mark_paid"]
    saved = widget(bound.actions["mark_paid"])
    statuses = []
    for row in (4, 5):
        asked = await run_widget_action(saved, "mark_paid", {"row": row}, **run)
        assert asked.consent is not None
        ran = await run_widget_action(
            saved, "mark_paid", {"row": row}, consent=asked.consent.token, **run
        )
        statuses.append(ran.status)
    assert statuses == [ActionStatus.OK, ActionStatus.FAILED]


async def test_a_condition_on_the_user_still_hides_a_tool_beside_one_that_waits() -> None:
    spec = _conditioned(_in_group_four, _is_staff, context_arguments=_asking())
    toolset = _toolset(spec)

    assert await toolset.get_tools(ctx_for(User(pk=1))) == {}
    assert "_is_staff." in (await toolset.get_instructions(ctx_for(User(pk=1))) or "")
    assert list(await toolset.get_tools(ctx_for(User(pk=1, is_staff=True)))) == ["widget"]


async def test_without_context_arguments_such_a_condition_is_still_asked_when_listing() -> None:
    assert await _toolset(_conditioned(_has_a_view)).get_tools(ctx_for(User(pk=1))) == {}


# --- refusals -----------------------------------------------------------------


@pytest.mark.parametrize("raised", [Http404("row 7"), Widget.DoesNotExist("row 7")])
async def test_a_row_build_does_not_find_answers_as_the_spec_s_own(raised: Exception) -> None:
    def build() -> dict[str, Any]:
        raise raised

    with pytest.raises(ToolFailed, match="^not found$"):
        await _call(_toolset(replace(_READ, context_arguments=_asking(build))), id=7)


@pytest.mark.parametrize("raised", [NotPermitted("Not yours."), PermissionDenied("Not yours.")])
async def test_a_refusal_in_build_is_a_denial(raised: Exception) -> None:
    def build() -> dict[str, Any]:
        raise raised

    with pytest.raises(NotPermitted, match="Not yours."):
        await _call(_toolset(replace(_READ, context_arguments=_asking(build))), id=7)


@pytest.mark.django_db(transaction=True)
async def test_a_replayed_call_builds_its_context_again() -> None:
    asked: list[Any] = []

    def build(*, user: Any, arguments: Any) -> dict[str, Any]:
        asked.append((user.pk, arguments["id"]))
        if user.pk != 1:
            raise PermissionDenied("Not yours.")
        return _build_view(arguments=arguments)

    toolset = _toolset(
        SelectorSpec(
            kind=SelectorKind.RETRIEVE,
            selector=lambda *, view: {"id": view.kwargs["id"]},
            permissions=allow(),
            context_arguments=_asking(build),
        )
    )
    replayed = [
        await replay_tool_call(
            [toolset],
            ReplayCall(toolset.id, "widget", {"id": 4}),
            AgentDeps(user=User(pk=pk)),
            mode=ReplayMode.REFRESH,
            audit_logger=NullAuditLogger(),
        )
        for pk in (1, 1, 2)
    ]

    assert asked == [(1, 4), (1, 4), (2, 4)]
    read = ReplayResult(ReplayStatus.OK, {"id": 4})
    assert replayed == [read, read, ReplayResult(ReplayStatus.REFUSED)]


# --- names refused when the tool is built -------------------------------------


@pytest.mark.parametrize("name", ["page", "limit", "ordering"])
def test_a_list_tool_s_own_argument_is_refused(name: str) -> None:
    with pytest.raises(ImproperlyConfigured, match=f"tool 'widget'.*{name}"):
        _toolset(replace(_LIST, context_arguments=_asking(_build_view, name)))


async def test_a_tool_that_does_not_page_may_ask_for_a_page() -> None:
    spec = ServiceSpec(
        service=lambda *, view: {"page": view.kwargs["page"]},
        permissions=allow(),
        atomic=False,
        context_arguments=_asking(_build_view, "page"),
    )

    assert await _call(_toolset(spec), page=3) == {"page": 3}


@pytest.mark.parametrize(
    "server", [ServerArguments(values={"id": 3}), ServerArguments(withheld=frozenset({"id"}))]
)
def test_a_server_argument_s_name_is_refused(server: ServerArguments) -> None:
    with pytest.raises(ImproperlyConfigured, match="tool 'widget'.*id"):
        _toolset(
            replace(_READ, context_arguments=_asking()), tool_server_arguments={"widget": server}
        )


def test_a_registered_seed_s_name_is_refused() -> None:
    with pytest.raises(ImproperlyConfigured, match="tool 'widget'.*id"):
        _toolset(
            replace(_READ, context_arguments=_asking()),
            pool_seeds=DEFAULT_POOL_SEEDS.extend(id=lambda: 3),
        )
