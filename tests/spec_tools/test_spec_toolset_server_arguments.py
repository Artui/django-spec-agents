from __future__ import annotations

import logging
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TypedDict

import django_service_specs
import pytest
from django.contrib.auth.models import User
from django.core.exceptions import ImproperlyConfigured
from django_service_specs import (
    DEFAULT_POOL_SEEDS,
    DataclassValidator,
    OutputField,
    Parameter,
    Parameters,
    PermissionCheck,
    SelectorKind,
    SelectorSpec,
    ServerArguments,
    ServiceSpec,
    ServiceValidationError,
    SpecRegistry,
)
from pydantic_ai import Agent, RunContext

from django_spec_agents import AgentDeps
from django_spec_agents.spec_tools import SpecCapability, SpecToolset, spec_toolset
from django_spec_agents.testing import tool_calling_model
from tests.spec_tools.kernel_specs import RowPresenter, allow
from tests.spec_tools.test_spec_toolset import (
    _call,
    _input_schema_of,
    _paged_spec,
    _rows,
    _SelectingPresenter,
    _tool_return,
    ctx_for,
)
from tests.spec_tools.testapp.models import Widget


class ArgumentsSeen(PermissionCheck):
    """Admits every call, and records the arguments it was asked with."""

    seen: dict[str, Any] | None = None

    def has_permission(self, principal: Any, spec: Any, *, arguments: Any = None) -> bool:
        ArgumentsSeen.seen = dict(arguments or {})
        return True


@pytest.fixture(autouse=True)
def _forget_the_last_call():
    ArgumentsSeen.seen = None


def _string(name: str, **kwargs: Any) -> Parameter:
    return Parameter(name, "string", **kwargs)


def _names_spec(
    selector: Any,
    *reads: Parameter,
    shapes: tuple[Parameter, ...] = (),
    presenter: RowPresenter | None = None,
) -> SelectorSpec:
    """A list of ``name`` rows, reading ``reads``, guarded by ``ArgumentsSeen``."""
    return SelectorSpec(
        kind=SelectorKind.LIST,
        selector=selector,
        reads=Parameters.of(*reads),
        shapes=Parameters.of(*shapes),
        presenter=presenter or RowPresenter(OutputField("name", "string")),
        permissions=[ArgumentsSeen()],
    )


def vendors_in_scope(*, project_pk: str | None = None, draw_request_pk: str | None = None):
    """The vendors a document may be matched to: its project's, or its draw request's."""
    return [{"name": f"project={project_pk} draw={draw_request_pk}"}]


def vendors_of_project(*, project_pk: str):
    """The vendors of one project."""
    return [{"name": f"project={project_pk}"}]


def any_vendors():
    """Every vendor."""
    return [{"name": "any"}]


def _scoped_spec(selector: Any = vendors_in_scope, *reads: Parameter) -> SelectorSpec:
    return _names_spec(selector, *(reads or (_string("project_pk"), _string("draw_request_pk"))))


def _required_spec() -> SelectorSpec:
    return _scoped_spec(vendors_of_project, _string("project_pk", required=True))


def _registry(**specs: SelectorSpec) -> SpecRegistry:
    registry = SpecRegistry()
    for name, spec in specs.items():
        registry.register(name, spec)
    return registry


_SCOPED = ServerArguments(values={"project_pk": "7"}, withheld=frozenset({"draw_request_pk"}))


# --- construction -------------------------------------------------------------


def test_a_tool_name_the_toolset_does_not_expose_is_refused_naming_it():
    """As every per-tool mapping is: a typo would otherwise bind nothing, silently."""
    with pytest.raises(ValueError, match=r"tool_server_arguments references unknown tool 'nope'"):
        SpecToolset(
            _registry(vendors=_scoped_spec()), tool_server_arguments={"nope": ServerArguments()}
        )


def test_a_name_the_spec_does_not_declare_is_refused_naming_the_tool():
    with pytest.raises(ImproperlyConfigured) as raised:
        SpecToolset(
            _registry(vendors=_scoped_spec()),
            tool_server_arguments={"vendors": ServerArguments(values={"tenant_pk": "1"})},
        )

    assert str(raised.value).startswith("SpecToolset tool 'vendors': ")
    assert "tenant_pk" in str(raised.value)


def test_a_bound_value_its_parameter_refuses_fails_at_construction():
    """A server value failing its own declaration is the server's bug, so it fails the mount."""
    spec = _scoped_spec(vendors_in_scope, Parameter("project_pk", "integer"))

    with pytest.raises(ImproperlyConfigured) as raised:
        SpecToolset(
            _registry(vendors=spec),
            tool_server_arguments={"vendors": ServerArguments(values={"project_pk": "seven"})},
        )

    assert str(raised.value).startswith("SpecToolset tool 'vendors': ")


def test_a_withheld_name_no_call_could_do_without_is_refused():
    """Withheld, the read is absent, and the selector declares it with no default."""
    with pytest.raises(ImproperlyConfigured) as raised:
        SpecToolset(
            _registry(vendors=_required_spec()),
            tool_server_arguments={"vendors": ServerArguments(withheld=frozenset({"project_pk"}))},
        )

    assert str(raised.value).startswith("SpecToolset tool 'vendors': ")
    assert "withholds project_pk" in str(raised.value)


def scoped_to_tenant(*, tenant: str):
    """The rows of one tenant."""
    return [{"name": tenant}]


def test_a_name_a_registered_seed_occupies_is_refused():
    """The check must use the toolset's seeds; the kernel's default set lacks ``tenant``."""
    seeds = DEFAULT_POOL_SEEDS.extend(tenant=lambda: "acme")

    with pytest.raises(ImproperlyConfigured, match=r"tool 'rows': .*pool seed") as raised:
        SpecToolset(
            {"rows": _names_spec(scoped_to_tenant, _string("tenant", reflected=True))},
            pool_seeds=seeds,
            tool_server_arguments={"rows": ServerArguments(values={"tenant": "other"})},
        )

    assert "a reflected read which a registered pool seed fills" in str(raised.value)
    assert "does not declare" not in str(raised.value)


# --- the advertised schema ----------------------------------------------------


def test_bound_and_withheld_names_leave_the_schema_and_its_required():
    """The reads reach the schema as parameters, and a list tool's arguments are added after."""
    registry = _registry(
        vendors=_scoped_spec(
            vendors_in_scope, _string("project_pk", required=True), _string("draw_request_pk")
        )
    )

    unbound = _input_schema_of(SpecToolset(registry), "vendors")
    bound = _input_schema_of(
        SpecToolset(registry, tool_server_arguments={"vendors": _SCOPED}), "vendors"
    )

    assert {"project_pk", "draw_request_pk"} <= set(unbound["properties"])
    assert unbound["required"] == ["project_pk"]
    assert not {"project_pk", "draw_request_pk"} & set(bound["properties"])
    assert "required" not in bound
    assert {k: v for k, v in unbound["properties"].items() if not k.endswith("_pk")} == bound[
        "properties"
    ]


def entry_on_page(*, page_pk: str, book: str, note: str = ""):
    """One entry, by its book and page."""
    return {"name": f"{book}{page_pk}{note}"}


def test_a_tool_with_no_channels_loses_the_bound_name_too():
    """A retrieve tool gains no page arguments, so its schema must lose a bound name too."""
    spec = SelectorSpec(
        kind=SelectorKind.RETRIEVE,
        selector=entry_on_page,
        reads=Parameters.of(
            _string("page_pk", required=True),
            _string("book", required=True),
            _string("note", default=""),
        ),
        presenter=RowPresenter(OutputField("name", "string")),
        permissions=[ArgumentsSeen()],
    )
    toolset = SpecToolset(
        {"entry": spec},
        tool_server_arguments={"entry": ServerArguments(values={"page_pk": "3"})},
    )

    schema = _input_schema_of(toolset, "entry")
    assert set(schema["properties"]) == {"book", "note"}
    assert schema["required"] == ["book"]


def fields_free(*, user: Any):
    """Every vendor, shaped by the ``fields`` the call sends."""
    return [{"name": "v"}]


def _shaped_spec(fields: Parameter, seen: dict[str, Any]) -> SelectorSpec:
    """``fields_free`` with ``fields`` as its one shape, whose render records the call's shapes."""
    return _names_spec(
        fields_free,
        shapes=(fields,),
        presenter=RowPresenter(OutputField("name", "string"), refuse=seen.update),
    )


async def test_a_bound_shape_is_not_offered_in_the_instructions():
    """The read-shaping line names every offered shape, so a bound one is not named."""
    registry = _registry(vendors=_shaped_spec(_string("fields"), {}))
    unbound = SpecToolset(registry)
    bound = SpecToolset(
        registry, tool_server_arguments={"vendors": ServerArguments(values={"fields": "name"})}
    )

    assert "`fields`" in (await unbound.get_instructions(ctx_for()) or "")
    assert "fields" not in (await bound.get_instructions(ctx_for()) or "")


# --- each call ----------------------------------------------------------------


@pytest.mark.django_db(transaction=True)
async def test_a_binding_fills_a_required_read_the_model_never_sends():
    """A server-supplied required read is never asked of the model, since binding runs first."""
    user = await User.objects.acreate(username="u")
    toolset = SpecToolset(
        _registry(vendors=_required_spec()),
        tool_server_arguments={"vendors": ServerArguments(values={"project_pk": "7"})},
    )
    agent = Agent(tool_calling_model("vendors", {}), deps_type=AgentDeps, toolsets=[toolset])

    result = await agent.run("go", deps=AgentDeps(user=user))

    assert _rows(_tool_return(result).content) == [{"name": "project=7"}]
    assert ArgumentsSeen.seen == {"project_pk": "7"}


@pytest.mark.django_db(transaction=True)
async def test_the_bound_value_outranks_the_one_the_model_sends(caplog):
    """The bound value is the one the selector and the permission check receive."""
    user = await User.objects.acreate(username="u")
    toolset = SpecToolset(
        _registry(vendors=_required_spec()),
        tool_server_arguments={"vendors": ServerArguments(values={"project_pk": "7"})},
    )
    agent = Agent(
        tool_calling_model("vendors", {"project_pk": "99"}), deps_type=AgentDeps, toolsets=[toolset]
    )

    with caplog.at_level(logging.WARNING, logger="django_spec_agents.spec_tools"):
        result = await agent.run("go", deps=AgentDeps(user=user))

    assert _rows(_tool_return(result).content) == [{"name": "project=7"}]
    assert ArgumentsSeen.seen == {"project_pk": "7"}
    (record,) = [r for r in caplog.records if "dropped caller-supplied" in r.getMessage()]
    assert record.levelno == logging.WARNING
    assert "'vendors'" in record.getMessage()
    assert "project_pk" in record.getMessage()
    assert not [r for r in caplog.records if "99" in r.getMessage()]


@pytest.mark.django_db(transaction=True)
async def test_a_withheld_name_takes_nothing_the_model_sends(caplog):
    """A ``null`` for an identifier the model never saw is dropped before any read."""
    user = await User.objects.acreate(username="u")
    toolset = SpecToolset(
        _registry(vendors=_scoped_spec()), tool_server_arguments={"vendors": _SCOPED}
    )

    with caplog.at_level(logging.WARNING, logger="django_spec_agents.spec_tools"):
        result = await _call(
            toolset, "vendors", user, {"project_pk": "99", "draw_request_pk": "null"}
        )

    assert _rows(result) == [{"name": "project=7 draw=None"}]
    assert ArgumentsSeen.seen == {"project_pk": "7"}
    assert (
        "dropped caller-supplied argument(s) draw_request_pk, project_pk, which "
        "tool_server_arguments keeps from the model"
    ) in caplog.text


@pytest.mark.django_db(transaction=True)
async def test_nothing_is_logged_when_the_model_sends_no_server_name(caplog):
    user = await User.objects.acreate(username="u")
    toolset = SpecToolset(
        _registry(vendors=_scoped_spec()), tool_server_arguments={"vendors": _SCOPED}
    )

    with caplog.at_level(logging.WARNING, logger="django_spec_agents.spec_tools"):
        await _call(toolset, "vendors", user, {})

    assert "dropped caller-supplied" not in caplog.text


@pytest.mark.django_db(transaction=True)
async def test_a_bound_shape_reaches_the_render():
    """A bound shape reaches the presenter as a sent one does, with the server's value winning."""
    user = await User.objects.acreate(username="u")
    seen: dict[str, Any] = {}
    toolset = SpecToolset(
        _registry(vendors=_shaped_spec(_string("fields"), seen)),
        tool_server_arguments={"vendors": ServerArguments(values={"fields": "name"})},
    )

    await _call(toolset, "vendors", user, {"fields": "secret"})

    assert seen == {"fields": "name"}


@pytest.mark.django_db(transaction=True)
async def test_a_withheld_read_falls_back_to_its_declared_default():
    """Withholding means the caller does not choose, not null: the declared default answers."""
    user = await User.objects.acreate(username="u")
    seen: dict[str, Any] = {}
    toolset = SpecToolset(
        _registry(vendors=_shaped_spec(_string("fields", default="name"), seen)),
        tool_server_arguments={"vendors": ServerArguments(withheld=frozenset({"fields"}))},
    )

    await _call(toolset, "vendors", user, {"fields": "secret"})

    assert seen == {"fields": "name"}


@pytest.mark.django_db(transaction=True)
async def test_a_tool_with_no_binding_is_untouched():
    """A binding is per tool: a sibling's call keeps what the model sent."""
    user = await User.objects.acreate(username="u")
    toolset = SpecToolset(
        _registry(vendors=_scoped_spec(), other=_scoped_spec()),
        tool_server_arguments={"vendors": _SCOPED},
    )

    result = await _call(toolset, "other", user, {"project_pk": "99"})

    assert _rows(result) == [{"name": "project=99 draw=None"}]
    assert "project_pk" in _input_schema_of(toolset, "other")["properties"]


@pytest.mark.django_db(transaction=True)
async def test_a_bound_selection_the_render_rejects_is_the_server_s_error_not_a_retry():
    """A bound read-shaping value is the server's, so a render rejecting it stays loud."""
    user = await User.objects.acreate(username="u")
    await Widget.objects.acreate(owner=user, name="a")
    toolset = SpecToolset(
        _registry(widgets=_paged_spec(_SelectingPresenter())),
        tool_server_arguments={"widgets": ServerArguments(values={"fields": "name, bogus"})},
    )

    with pytest.raises(ServiceValidationError, match="`bogus` field is not found"):
        await _call(toolset, "widgets", user, {})


# --- a consumer scoping each run ----------------------------------------------
#
# A document-enrichment run is scoped to the document's project, or else its draw
# request. One rule decides which tools the run scopes: a tool counts as scoped
# only if the run binds one of its scope names; its optional siblings are then
# the server's as well, and a required one the run does not bind stays the
# model's to send. That rule is one small function from the registry and the
# run's scope to the bindings, so the toolset is not subclassed for it.
#
# The function is the registry page's own example, run as written, so the page
# cannot drift from what these tests hold.

_DOCS_PAGE = (
    Path(__file__).resolve().parent.parent.parent / "docs" / "spec-tools" / "spec-registry.md"
)


def _docs_recipe(registry: SpecRegistry, scope: Mapping[str, str]) -> dict[str, Any]:
    """Run the registry page's per-run scope example over ``registry`` and ``scope``."""
    blocks = re.findall(r"```python\n(.*?)```", _DOCS_PAGE.read_text(), flags=re.DOTALL)
    (block,) = [block for block in blocks if "def scope_bindings" in block]
    namespace: dict[str, Any] = {
        "ServerArguments": ServerArguments,
        "SpecToolset": SpecToolset,
        "registry": registry,
        "scope": scope,
    }
    exec(block, namespace)
    return namespace


@pytest.mark.django_db(transaction=True)
async def test_a_run_scoped_to_a_project_binds_it_and_withholds_the_sibling():
    user = await User.objects.acreate(username="u")
    registry = _registry(
        list_document_vendors=_scoped_spec(),
        list_vendors=_names_spec(any_vendors),
    )
    recipe = _docs_recipe(registry, {"project_pk": "7"})
    toolset = recipe["toolset"]
    # The model reaches for the scope anyway: a guessed project and a placeholder draw request.
    agent = Agent(
        tool_calling_model(
            "list_document_vendors", {"project_pk": "99", "draw_request_pk": "null"}
        ),
        deps_type=AgentDeps,
        toolsets=[toolset],
    )

    result = await agent.run("enrich", deps=AgentDeps(user=user))

    assert _rows(_tool_return(result).content) == [{"name": "project=7 draw=None"}]
    assert ArgumentsSeen.seen == {"project_pk": "7"}
    schema = _input_schema_of(toolset, "list_document_vendors")
    assert not {"project_pk", "draw_request_pk"} & set(schema["properties"])
    assert "list_vendors" not in recipe["scope_bindings"](registry, {"project_pk": "7"})


@pytest.mark.django_db(transaction=True)
async def test_a_tool_reading_only_scope_names_the_run_does_not_bind_keeps_them():
    """A tool reading only ``draw_request_pk`` has no binding in a scoped run."""
    user = await User.objects.acreate(username="u")
    registry = _registry(
        list_draw_vendors=_scoped_spec(vendors_in_scope, _string("draw_request_pk"))
    )
    recipe = _docs_recipe(registry, {"project_pk": "7"})
    toolset = recipe["toolset"]

    result = await _call(toolset, "list_draw_vendors", user, {"draw_request_pk": "3"})

    assert _rows(result) == [{"name": "project=None draw=3"}]
    assert "draw_request_pk" in _input_schema_of(toolset, "list_draw_vendors")["properties"]
    assert recipe["scope_bindings"](registry, {"project_pk": "7"}) == {}


def vendors_of_document(*, document_pk: str, project_pk: str | None = None):
    """The vendors a document may be matched to, within its project if one is given."""
    return [{"name": f"project={project_pk} document={document_pk}"}]


@pytest.mark.django_db(transaction=True)
async def test_a_required_scope_name_the_run_does_not_bind_stays_the_model_s():
    """A scoped tool's sibling it cannot run without is not withheld: no call could supply it."""
    user = await User.objects.acreate(username="u")
    registry = _registry(
        list_document_vendors=_scoped_spec(
            vendors_of_document, _string("project_pk"), _string("document_pk", required=True)
        )
    )
    toolset = _docs_recipe(registry, {"project_pk": "7"})["toolset"]

    result = await _call(
        toolset, "list_document_vendors", user, {"project_pk": "99", "document_pk": "5"}
    )

    assert _rows(result) == [{"name": "project=7 document=5"}]
    schema = _input_schema_of(toolset, "list_document_vendors")
    assert "project_pk" not in schema["properties"]
    assert schema["required"] == ["document_pk"]


def widgets_in_project(*, user: Any, project_pk: int) -> Any:
    """The acting user's widgets in one project, a price ceiling standing in for it."""
    return Widget.objects.filter(owner=user, price__lte=project_pk).order_by("pk")


class _NoKeys(TypedDict):
    """Nothing filled: a provider that only reads."""


@pytest.mark.django_db(transaction=True)
async def test_a_bound_read_reaches_the_selector_and_a_provider_alike():
    """A read the spec declares and the server binds is the argument the selector receives."""
    seen: dict[str, Any] = {}

    def scope_provider(project_pk: int) -> _NoKeys:
        seen["project_pk"] = project_pk
        return _NoKeys()

    user = await User.objects.acreate(username="u")
    await Widget.objects.acreate(name="cheap", price=5, owner=user)
    await Widget.objects.acreate(name="dear", price=15, owner=user)
    spec = SelectorSpec(
        kind=SelectorKind.LIST,
        selector=widgets_in_project,
        reads=Parameters.of(Parameter("project_pk", "integer", required=True)),
        kwargs=scope_provider,
        presenter=RowPresenter(OutputField("name", "string")),
        permissions=allow(),
    )
    toolset = SpecToolset(
        _registry(list_widgets=spec),
        tool_server_arguments={"list_widgets": ServerArguments(values={"project_pk": 7})},
    )

    result = await _call(toolset, "list_widgets", user, {"project_pk": 99})

    assert [row["name"] for row in _rows(result)] == ["cheap"]
    assert seen == {"project_pk": 7}
    assert "project_pk" not in _input_schema_of(toolset, "list_widgets").get("properties", {})
    unbound = _input_schema_of(SpecToolset(_registry(list_widgets=spec)), "list_widgets")
    assert unbound["properties"]["project_pk"]["type"] == "integer"
    assert unbound["required"] == ["project_pk"]


# --- the capability -----------------------------------------------------------


@pytest.mark.django_db(transaction=True)
async def test_the_capability_forwards_the_bindings():
    user = await User.objects.acreate(username="u")
    capability = SpecCapability(
        _registry(vendors=_scoped_spec()), tool_server_arguments={"vendors": _SCOPED}
    )
    toolset = capability.get_toolset()

    result = await _call(toolset, "vendors", user, {"project_pk": "99"})

    assert _rows(result) == [{"name": "project=7 draw=None"}]
    assert "project_pk" not in _input_schema_of(toolset, "vendors")["properties"]


# --- a mount declares no channels ---------------------------------------------


_MOUNT_LEVEL_CHANNELS = [
    ("query_params", [_string("fields")]),
    ("tool_query_params", {"vendors": [_string("fields")]}),
    ("url_kwargs", [_string("tenant_pk")]),
    ("tool_url_kwargs", {"vendors": [_string("tenant_pk")]}),
]


@pytest.mark.parametrize(("knob", "value"), _MOUNT_LEVEL_CHANNELS)
@pytest.mark.parametrize("build", [SpecToolset, SpecCapability], ids=["toolset", "capability"])
def test_a_mount_level_channel_declaration_is_an_unknown_keyword(build, knob, value):
    """A value the model may not choose is ``tool_server_arguments``."""
    with pytest.raises(TypeError, match=rf"unexpected keyword argument '{knob}'"):
        build({"vendors": _names_spec(any_vendors)}, **{knob: value})


@pytest.mark.django_db(transaction=True)
async def test_the_bindings_are_read_once_when_the_toolset_is_built():
    """A mapping changed after build binds nothing new; the check ran on the original."""
    user = await User.objects.acreate(username="u")
    bindings = {"vendors": _SCOPED}
    toolset = SpecToolset(_registry(vendors=_scoped_spec()), tool_server_arguments=bindings)

    bindings["vendors"] = ServerArguments()
    result = await _call(toolset, "vendors", user, {"project_pk": "99"})

    assert _rows(result) == [{"name": "project=7 draw=None"}]
    assert "project_pk" not in _input_schema_of(toolset, "vendors")["properties"]


@pytest.mark.django_db(transaction=True)
async def test_a_malformed_value_for_a_bound_name_never_refuses_the_call():
    """The model's value is dropped before the shape check, so a wrong type costs no retry."""
    user = await User.objects.acreate(username="u")
    toolset = SpecToolset(
        {"vendors": _names_spec(vendors_of_project, _string("project_pk"))},
        tool_server_arguments={"vendors": ServerArguments(values={"project_pk": "7"})},
    )

    result = await _call(toolset, "vendors", user, {"project_pk": 12345})

    assert _rows(result) == [{"name": "project=7"}]


# --- a per-call seed under a bound or withheld name ---------------------------


class _SeedsTenant(SpecToolset):
    """A toolset whose ``call_seeds`` returns ``tenant``, as a run-scoped hook does."""

    def call_seeds(
        self, *, ctx: RunContext[Any], tool_name: str
    ) -> Mapping[str, Callable[..., Any]]:
        return {"tenant": lambda: "SEED"}


_SELECTOR_RAN: list[str | None] = []


def tenant_rows(*, tenant: str | None = None):
    """Records the ``tenant`` it was handed, so a test can tell it never ran."""
    _SELECTOR_RAN.append(tenant)
    return [{"name": str(tenant)}]


@pytest.fixture(autouse=True)
def _forget_the_selector_runs():
    _SELECTOR_RAN.clear()


def _tenant_selector() -> SelectorSpec:
    return _names_spec(tenant_rows, _string("tenant", reflected=True))


@dataclass
class _Move:
    tenant: str = "DEFAULT"


def move_to_tenant(data: _Move, tenant: str) -> dict[str, str]:
    """Reports which value reached the Validator field and which the service parameter."""
    return {"validator_field": data.tenant, "service_parameter": tenant}


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    "server",
    [
        pytest.param(ServerArguments(values={"tenant": "BOUND"}), id="bound"),
        pytest.param(ServerArguments(withheld=frozenset({"tenant"})), id="withheld"),
    ],
)
async def test_a_call_seed_under_a_bound_or_withheld_name_is_refused_at_the_call(server):
    """A seed on ``pool_seeds`` is refused at build, and a per-call one at the call."""
    user = await User.objects.acreate(username="u")
    toolset = _SeedsTenant({"t": _tenant_selector()}, tool_server_arguments={"t": server})

    with pytest.raises(ImproperlyConfigured, match=r"tool 't': .*tenant.*pool seed") as raised:
        await _call(toolset, "t", user)

    assert "reflected read which a registered pool seed fills" in str(raised.value)
    assert _SELECTOR_RAN == []


@pytest.mark.django_db(transaction=True)
async def test_a_bound_validator_field_and_a_call_seed_of_the_same_name_both_reach_the_call():
    """The mount route accepts this: the Validator field is bound, the parameter seeded."""
    user = await User.objects.acreate(username="u")
    spec = ServiceSpec(
        service=move_to_tenant,
        validator=django_service_specs.DataclassValidator(_Move),
        atomic=False,
        permissions=allow(),
    )
    seeded = DEFAULT_POOL_SEEDS.extend(tenant=lambda: "SEED")
    server = ServerArguments(values={"tenant": "BOUND"})

    on_the_mount = SpecToolset({"t": spec}, pool_seeds=seeded, tool_server_arguments={"t": server})
    per_call = _SeedsTenant({"t": spec}, tool_server_arguments={"t": server})

    expected = {"validator_field": "BOUND", "service_parameter": "SEED"}
    assert await _call(on_the_mount, "t", user) == expected
    assert await _call(per_call, "t", user) == expected


@pytest.mark.django_db(transaction=True)
async def test_the_binding_check_runs_only_for_a_bound_tool_with_a_call_seed(monkeypatch):
    """Holds each conjunct of the guard in ``SpecToolset._call_spec``."""
    user = await User.objects.acreate(username="u")
    unbound_seeded = _SeedsTenant({"t": _tenant_selector()})
    bound_unseeded = SpecToolset(
        {"t": _tenant_selector()},
        tool_server_arguments={"t": ServerArguments(values={"tenant": "BOUND"})},
    )
    checked: list[object] = []
    monkeypatch.setattr(
        spec_toolset, "check_server_arguments", lambda *a, **kw: checked.append((a, kw))
    )

    unbound_result = await _call(unbound_seeded, "t", user)
    bound_result = await _call(bound_unseeded, "t", user)

    assert checked == []
    assert _rows(unbound_result) == [{"name": "SEED"}]
    assert _rows(bound_result) == [{"name": "BOUND"}]


@pytest.mark.parametrize("name", ["view", "request"])
@pytest.mark.parametrize(
    "bind",
    [
        pytest.param(lambda name: ServerArguments(values={name: "BOUND"}), id="bound"),
        pytest.param(lambda name: ServerArguments(withheld=frozenset({name})), id="withheld"),
    ],
)
def test_a_binding_on_a_name_every_call_registers_is_refused_when_the_toolset_is_built(name, bind):
    """Each call registers ``request`` and ``view``, which no ``pool_seeds`` can hold."""
    with pytest.raises(ImproperlyConfigured, match=rf"tool 't': .*{name}.*pool seed") as raised:
        SpecToolset(
            {"t": _names_spec(tenant_rows, _string(name, reflected=True))},
            tool_server_arguments={"t": bind(name)},
        )

    assert "reflected read which a registered pool seed fills" in str(raised.value)


@dataclass
class _Address:
    city: str = ""
    secret: str = ""


@dataclass
class _Line:
    sku: str = ""
    secret: str = ""


@dataclass
class _Order:
    address: _Address = field(default_factory=_Address)
    lines: list[_Line] = field(default_factory=list)


_orders: list[Any] = []


def _place_order(data: _Order) -> dict[str, str]:
    _orders.append(data)
    return {"city": data.address.city}


def _place_lines(data: list[_Line]) -> dict[str, int]:
    _orders.append(data)
    return {"placed": len(data)}


def _order_spec(**kwargs: Any) -> ServiceSpec:
    return ServiceSpec(
        service=_place_order,
        validator=DataclassValidator(_Order),
        atomic=False,
        permissions=allow(),
        **kwargs,
    )


def _lines_spec() -> ServiceSpec:
    return ServiceSpec(
        service=_place_lines,
        validator=DataclassValidator(_Line),
        many=True,
        atomic=False,
        permissions=allow(),
    )


@dataclass(frozen=True)
class _Depot:
    city: str = ""
    secret: str = ""


@dataclass
class _Shipment:
    depot: _Depot = _Depot(city="Riga", secret="d3f4ult")


def _ship(data: _Shipment) -> dict[str, str]:
    return {"city": data.depot.city}


def _bound_schema(spec: ServiceSpec, *withheld: str) -> dict[str, Any]:
    server = ServerArguments(withheld=frozenset(withheld))
    toolset = SpecToolset({"t": spec}, tool_server_arguments={"t": server})
    return _input_schema_of(toolset, "t")


def test_a_withheld_path_is_not_offered_in_an_object_or_a_list():
    properties = _bound_schema(_order_spec(), "address.secret", "lines.secret")["properties"]

    assert sorted(properties["address"]["properties"]) == ["city"]
    assert sorted(properties["lines"]["items"]["properties"]) == ["sku"]


def test_a_withheld_path_is_not_offered_in_the_rows_of_a_many_spec():
    spec = _lines_spec()

    schema = _bound_schema(spec, f"{spec.many_argument}.secret")

    rows = schema["properties"][spec.many_argument]["items"]
    assert sorted(rows["properties"]) == ["sku"]


def test_a_schema_fragment_cannot_offer_a_withheld_path_again():
    """A fragment's ``properties`` replaces the derived one, so it is cut at the same depth."""
    part = {
        "type": "object",
        "properties": {"secret": {"type": "string"}, "kept": {"type": "string"}},
        "required": ["secret", "kept"],
    }
    fragment = {
        "properties": {"address": part, "lines": {"type": "array", "items": part}},
    }
    spec = _order_spec(metadata={"json_schema": {"input": fragment}})

    properties = _bound_schema(spec, "address.secret", "lines.secret")["properties"]

    for node in (properties["address"], properties["lines"]["items"]):
        assert sorted(node["properties"]) == ["kept"]
        assert node["required"] == ["kept"]


_SECRET_OBJECT = {"type": "object", "properties": {"secret": {"type": "string"}}}


@pytest.mark.parametrize(
    "written",
    [
        True,
        False,
        {"type": "array", "items": True},
        {"type": "array", "prefixItems": [_SECRET_OBJECT], "items": False},
        {"type": "array", "items": [_SECRET_OBJECT]},
        {"anyOf": [_SECRET_OBJECT]},
        {"type": "object", "properties": None},
        {"type": "object", "required": True},
    ],
    ids=[
        "true",
        "false",
        "items",
        "prefix-items",
        "tuple",
        "any-of",
        "null-properties",
        "required",
    ],
)
def test_a_fragment_shape_that_is_not_cut_is_advertised_as_written(written):
    spec = _order_spec(metadata={"json_schema": {"input": {"properties": {"address": written}}}})

    properties = _bound_schema(spec, "address.secret")["properties"]

    assert properties["address"] == written


def test_a_fragment_node_with_items_and_properties_loses_the_withheld_path_in_both():
    part = {
        "properties": {"secret": {"type": "string"}, "kept": {"type": "string"}},
        "required": ["secret"],
    }
    fragment = {"properties": {"address": {**part, "items": part}}}
    spec = _order_spec(metadata={"json_schema": {"input": fragment}})

    address = _bound_schema(spec, "address.secret")["properties"]["address"]

    for node in (address, address["items"]):
        assert sorted(node["properties"]) == ["kept"]
        assert "required" not in node


@dataclass
class _Parcel:
    address: _Address = field(default_factory=_Address)
    secret: str = ""


def test_a_withheld_name_leaves_the_field_of_the_same_name_inside_an_argument():
    spec = ServiceSpec(
        service=_ship,
        validator=DataclassValidator(_Parcel),
        atomic=False,
        permissions=allow(),
    )

    properties = _bound_schema(spec, "secret")["properties"]

    assert "secret" not in properties
    assert sorted(properties["address"]["properties"]) == ["city", "secret"]


def test_a_default_holding_a_withheld_field_is_not_stated():
    """The toolset hands the kernel its binding, which leaves such a default out."""
    spec = ServiceSpec(
        service=_ship,
        validator=DataclassValidator(_Shipment),
        atomic=False,
        permissions=allow(),
    )

    depot = _bound_schema(spec, "depot.secret")["properties"]["depot"]

    assert sorted(depot["properties"]) == ["city"]
    assert "default" not in depot


def test_a_schema_fragment_that_lists_no_fields_at_a_withheld_path_stays_as_written():
    fragment = {"properties": {"address": {"type": "object", "description": "Where to."}}}
    spec = _order_spec(metadata={"json_schema": {"input": fragment}})

    properties = _bound_schema(spec, "address.secret")["properties"]

    assert properties["address"] == {"type": "object", "description": "Where to."}


@pytest.mark.django_db(transaction=True)
async def test_a_withheld_path_the_model_sends_reaches_no_service_and_is_logged(caplog):
    """The log names the paths the call held, never what was sent under them."""
    _orders.clear()
    user = await User.objects.acreate(username="u")
    server = ServerArguments(withheld=frozenset({"address.secret", "lines.secret"}))
    toolset = SpecToolset({"t": _order_spec()}, tool_server_arguments={"t": server})
    sent = {
        "address": {"city": "Riga", "secret": "s3cr3t-a"},
        "lines": [{"sku": "1"}, {"sku": "2", "secret": "s3cr3t-b"}],
    }

    with caplog.at_level(logging.WARNING, logger="django_spec_agents.spec_tools"):
        await _call(toolset, "t", user, sent)

    assert _orders == [_Order(_Address(city="Riga"), [_Line(sku="1"), _Line(sku="2")])]
    assert (
        "Tool 't': dropped caller-supplied argument(s) address.secret, lines.secret, which "
        "tool_server_arguments keeps from the model"
    ) in caplog.text
    assert "s3cr3t" not in caplog.text


@pytest.mark.django_db(transaction=True)
async def test_a_withheld_path_the_call_does_not_hold_is_not_logged(caplog):
    _orders.clear()
    user = await User.objects.acreate(username="u")
    server = ServerArguments(withheld=frozenset({"address.secret", "lines.secret"}))
    toolset = SpecToolset({"t": _order_spec()}, tool_server_arguments={"t": server})

    with caplog.at_level(logging.WARNING, logger="django_spec_agents.spec_tools"):
        await _call(toolset, "t", user, {"address": {"city": "Riga"}, "lines": [{"sku": "1"}]})

    assert _orders == [_Order(_Address(city="Riga"), [_Line(sku="1")])]
    assert "dropped caller-supplied" not in caplog.text


@pytest.mark.parametrize(
    "server",
    [ServerArguments(withheld=frozenset({"ordering"})), ServerArguments({"ordering": "name"})],
    ids=["withheld", "bound"],
)
def test_an_ordering_the_server_answers_is_not_named_in_the_instructions(server):
    registry = _registry(vendors=_names_spec(any_vendors, _string("ordering")))

    unbound = SpecToolset(registry)
    bound = SpecToolset(registry, tool_server_arguments={"vendors": server})

    assert "`ordering`" in (unbound._derived_instructions or "")
    assert "`ordering`" not in (bound._derived_instructions or "")
