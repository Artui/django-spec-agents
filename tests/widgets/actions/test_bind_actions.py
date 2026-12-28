from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import Any

import pytest
from django_service_specs import Impersonating
from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.tools import ToolDefinition
from pydantic_ai.toolsets import ExternalToolset

from django_spec_agents import AgentDeps
from django_spec_agents.widgets.actions.bind_actions import bind_actions
from django_spec_agents.widgets.actions.types.bind_status import BindStatus
from django_spec_agents.widgets.actions.types.bound_actions import BoundActions
from django_spec_agents.widgets.types.widget_scope import WidgetScope
from tests.policy.audit.capturing_audit_logger import CapturingAuditLogger
from tests.widgets.actions.utils import BROKEN_SCHEMAS, PAY, Ledger, button, surface, with_schema


class _Binder:
    """A scripted model that answers once, with a proposal, a text, an error or a wait."""

    def __init__(self, answer: Any = None) -> None:
        self.answer = answer
        self.requests: list[tuple[str, AgentInfo]] = []
        self.model = FunctionModel(self._answer, model_name="scripted")

    async def _answer(self, messages: Any, info: AgentInfo) -> ModelResponse:
        self.requests.append((str(messages[-1].parts[-1].content), info))
        if self.answer is None:
            await asyncio.sleep(60)
        if isinstance(self.answer, Exception):
            raise self.answer
        if isinstance(self.answer, str):
            return ModelResponse([TextPart(self.answer)])
        return ModelResponse([ToolCallPart("bind_actions", {"actions": self.answer})])


def _proposed(
    action: str = "mark_paid",
    tool: str = "set_status",
    *,
    fixed: Any = (("status", "paid"),),
    context: Any = (("invoice", "invoice"),),
) -> dict[str, Any]:
    return {
        "action": action,
        "tool": tool,
        "fixed": [{"argument": name, "value": value} for name, value in fixed],
        "context": [{"argument": name, "key": key} for name, key in context],
    }


async def _bind(
    binder: _Binder, *components: dict[str, Any], audit: Any = None, **options: Any
) -> BoundActions:
    data = options.pop("data", None)
    return await bind_actions(
        surface(*(components or [button()]), data=data),
        **{
            "action_tools": ["set_status"],
            "scope": WidgetScope.PERSONAL,
            "model": binder.model,
            "toolsets": [Ledger().toolset],
            "deps": AgentDeps(user="saver"),
            "audit_logger": audit or CapturingAuditLogger(),
            **options,
        },
    )


async def test_a_button_is_bound_to_the_tool_the_model_names() -> None:
    audit, ledger = CapturingAuditLogger(), Ledger()

    bound = await _bind(_Binder([_proposed()]), audit=audit, toolsets=[ledger.toolset])

    assert (bound.actions, bound.unbound, bound.status) == (
        {"mark_paid": PAY},
        [],
        BindStatus.COMPLETE,
    )
    assert ledger.calls == []
    assert bound.model == "scripted"
    assert bound.input_tokens > 0 < bound.output_tokens
    [event] = audit.events
    assert (event.tool_name, event.success, event.error) == ("widget.bind_actions", True, None)
    assert json.loads(event.arguments_repr) == {
        "model": "scripted",
        "input_tokens": bound.input_tokens,
        "output_tokens": bound.output_tokens,
        "bound": 1,
        "unbound": 0,
    }


async def test_the_model_sees_the_components_and_the_listed_tools_and_no_data() -> None:
    def delete_invoice(invoice: int) -> None: ...

    ledger = Ledger()
    ledger.toolset.add_function(delete_invoice)
    binder = _Binder([])

    await _bind(
        binder,
        button(label="Mark as paid"),
        toolsets=[ledger.toolset],
        data={"client": "Blue Harbour"},
    )

    [(prompt, info)] = binder.requests
    assert "Mark as paid" in prompt and '"set_status"' in prompt and '"late"' in prompt
    assert "Blue Harbour" not in prompt and "delete_invoice" not in prompt
    assert "Other people" not in (info.instructions or "")
    assert [tool.name for tool in info.output_tools] == ["bind_actions"]
    assert info.function_tools == []


@pytest.mark.parametrize(
    "proposals",
    [
        [],
        [_proposed("archive")],
        [_proposed(tool="delete_invoice")],
        [_proposed(), _proposed(fixed=[("status", "late")])],
        [_proposed(fixed=[])],
        [_proposed(fixed=[("status", "paid"), ("by", 1)])],
        [_proposed(fixed=[("status", "paid"), ("status", "late")])],
        [_proposed(fixed=[("status", "paid"), ("invoice", 7)])],
        [_proposed(context=[("invoice", "id")])],
    ],
)
async def test_a_proposal_that_fails_a_check_leaves_the_button_unbound(proposals: Any) -> None:
    bound = await _bind(_Binder(proposals))

    assert (bound.actions, bound.unbound, bound.status) == (
        {},
        ["mark_paid"],
        BindStatus.COMPLETE,
    )


async def test_one_bad_proposal_does_not_cost_the_others() -> None:
    late = _proposed("mark_late", fixed=[("status", "late")], context=[("invoice", "a/~b")])
    binder = _Binder([_proposed(tool="gone"), late])

    bound = await _bind(binder, button(), button("mark_late", {"a/~b": 7}))

    assert bound.unbound == ["mark_paid"]
    assert bound.actions["mark_late"].context == {"invoice": "/a~1~0b"}


async def test_a_shared_widget_binds_only_values_its_tools_schema_lists() -> None:
    noted = [_proposed(fixed=[("status", "paid"), ("note", "by Ann")])]
    binder = _Binder(noted)

    assert (await _bind(_Binder(noted))).unbound == []
    assert (await _bind(binder, scope=WidgetScope.SHARED)).unbound == ["mark_paid"]
    assert "Other people" in (binder.requests[0][1].instructions or "")
    assert (await _bind(_Binder([_proposed()]), scope=WidgetScope.SHARED)).unbound == []


@pytest.mark.parametrize(
    "options",
    [
        {"action_tools": []},
        {"action_tools": ["delete_invoice"]},
        {"read_only_tools": ["set_status"]},
        {"toolsets": [Ledger(metadata={"annotations": {"readOnlyHint": True}}).toolset]},
        {
            "toolsets": [
                ExternalToolset(
                    [ToolDefinition(name="set_status", parameters_json_schema={})], id="tools"
                )
            ]
        },
    ],
)
async def test_no_model_is_asked_where_no_listed_tool_writes(options: dict[str, Any]) -> None:
    binder, audit = _Binder([_proposed()]), CapturingAuditLogger()

    bound = await _bind(binder, audit=audit, **options)

    assert (bound.status, bound.unbound) == (BindStatus.NOTHING_TO_BIND, ["mark_paid"])
    assert (binder.requests, audit.events[0].success) == ([], True)


async def test_a_surface_with_no_button_opens_no_toolset() -> None:
    opened: list[str] = []
    watched = Ledger().toolset.filtered(lambda ctx, tool: not opened.append(tool.name))
    binder = _Binder([])

    bound = await _bind(binder, {"id": "root", "component": "Text"}, toolsets=[watched])

    assert (bound.status, bound.unbound, binder.requests) == (BindStatus.NOTHING_TO_BIND, [], [])
    assert opened == []
    await _bind(binder, toolsets=[watched])
    assert opened == ["set_status"]


async def test_the_audit_line_names_the_tenant_and_the_address() -> None:
    audit = CapturingAuditLogger()
    deps = AgentDeps(
        user="saver", ip_address="192.0.2.1", principal="bot", chain=(("agent", "triage"),)
    )

    await _bind(_Binder([]), audit=audit, deps=deps, organization_id="acme")

    assert (audit.events[0].organization_id, audit.events[0].ip_address) == ("acme", "192.0.2.1")
    assert audit.events[0].chain == (("agent", "triage"),)
    assert audit.events[0].impersonated is None


async def test_the_audit_line_names_whom_an_impersonated_save_was_for() -> None:
    audit = CapturingAuditLogger()
    staff = SimpleNamespace(pk=1)
    deps = AgentDeps(user=staff, principal=Impersonating(staff, "ana"))

    await _bind(_Binder([]), audit=audit, deps=deps)

    assert (audit.events[0].impersonated, audit.events[0].chain) == (("user", "ana"), None)
    assert (audit.events[0].user_id, audit.events[0].clearance) == ("1", None)


async def test_toolsets_given_once_are_enough() -> None:
    given = (toolset for toolset in [Ledger().toolset])

    assert (await _bind(_Binder([_proposed()]), toolsets=given)).actions == {"mark_paid": PAY}


async def test_a_scope_no_one_knows_is_a_shared_one() -> None:
    noted = [_proposed(fixed=[("status", "paid"), ("note", "by Ann")])]

    assert (await _bind(_Binder(noted), scope="new_scope")).unbound == ["mark_paid"]


@pytest.mark.parametrize("broken", BROKEN_SCHEMAS)
async def test_a_schema_that_is_not_one_never_fails_a_save(broken: dict[str, Any]) -> None:
    toolset = with_schema(Ledger().toolset, broken)

    for scope in WidgetScope:
        bound = await _bind(_Binder([_proposed()]), toolsets=[toolset], scope=scope)
        assert bound.status == BindStatus.COMPLETE


async def test_a_surface_that_holds_no_components_has_nothing_to_bind() -> None:
    operations = [
        {"createSurface": None},
        {"createSurface": 5},
        {"updateComponents": {"components": 5}},
    ]

    bound = await bind_actions(
        operations,
        action_tools=["set_status"],
        scope=WidgetScope.PERSONAL,
        model=_Binder([]).model,
        toolsets=[],
        deps=AgentDeps(user="saver"),
        audit_logger=CapturingAuditLogger(),
    )

    assert bound.status == BindStatus.NOTHING_TO_BIND


@pytest.mark.parametrize("answer", ["I cannot.", [{"action": 1}], RuntimeError("Blue Harbour")])
async def test_a_model_that_fails_is_asked_once_and_never_raises(
    answer: Any, caplog: pytest.LogCaptureFixture
) -> None:
    binder, audit = _Binder(answer), CapturingAuditLogger()

    bound = await _bind(binder, audit=audit)

    assert (bound.status, bound.unbound) == (BindStatus.MODEL_FAILED, ["mark_paid"])
    assert (len(binder.requests), audit.events[0].error) == (1, "model_failed")
    assert "failed to bind" in caplog.text
    assert "Blue Harbour" not in caplog.text


async def test_a_model_that_cannot_be_built_is_a_failed_one() -> None:
    bound = await _bind(_Binder(), model="nobody:no-such-model")

    assert (bound.status, bound.model) == (BindStatus.MODEL_FAILED, "nobody:no-such-model")


async def test_the_time_limit_leaves_every_button_unbound() -> None:
    audit = CapturingAuditLogger()

    bound = await _bind(_Binder(), audit=audit, timeout=0.05)

    assert (bound.status, bound.unbound) == (BindStatus.TIMED_OUT, ["mark_paid"])
    assert audit.events[0].error == "timed_out"


async def test_a_cancelled_save_still_records_its_cost() -> None:
    audit, binder = CapturingAuditLogger(), _Binder()
    task = asyncio.create_task(_bind(binder, audit=audit))
    while not binder.requests:
        await asyncio.sleep(0)
    task.cancel()

    with pytest.raises(asyncio.CancelledError):
        await task

    assert audit.events[0].error == "interrupted"
