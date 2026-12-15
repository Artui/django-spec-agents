from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest
from django.core.exceptions import PermissionDenied
from django_service_specs import Parameter, Parameters, ServiceSpec
from pydantic_ai import ApprovalRequired, RunContext
from pydantic_ai.tools import ToolDefinition
from pydantic_ai.toolsets import ExternalToolset, FunctionToolset, WrapperToolset

from django_spec_agents import AgentDeps
from django_spec_agents.connectors import ConnectorLimits, snapshot_tool
from django_spec_agents.connectors.connector_toolset import ConnectorToolset
from django_spec_agents.spec_tools import SpecToolset
from django_spec_agents.types.connector_metadata_key import CONNECTOR_METADATA_KEY
from django_spec_agents.types.x_confirm_key import X_CONFIRM_KEY
from django_spec_agents.widgets.actions.run_widget_action import run_widget_action
from django_spec_agents.widgets.actions.types.action_binding import ActionBinding
from django_spec_agents.widgets.actions.types.action_consent import ActionConsent
from django_spec_agents.widgets.actions.types.action_result import ActionResult
from django_spec_agents.widgets.actions.types.action_status import ActionStatus
from django_spec_agents.widgets.types.widget_scope import WidgetScope
from tests.policy.audit.capturing_audit_logger import CapturingAuditLogger
from tests.spec_tools.kernel_specs import DenyAll, allow
from tests.widgets.actions.utils import BROKEN_SCHEMAS, CLICK, PAY, Ledger, widget, with_schema

ASKS = ActionStatus.CONSENT


async def _click(
    toolset: Any,
    on: Any = None,
    context: Any = CLICK,
    *,
    name: str = "mark_paid",
    audit: Any = None,
    user: Any = None,
    **options: Any,
) -> ActionResult:
    return await run_widget_action(
        widget(PAY) if on is None else on,
        name,
        context,
        toolsets=[toolset],
        deps=AgentDeps(user=user or SimpleNamespace(pk=1)),
        audit_logger=audit or CapturingAuditLogger(),
        **options,
    )


async def _token(*args: Any, **options: Any) -> str:
    asked = await _click(*args, **options)
    assert asked.consent is not None, asked
    return asked.consent.token


async def test_a_click_asks_first_and_runs_what_the_person_agreed_to() -> None:
    ledger, audit = Ledger(), CapturingAuditLogger()

    asked = await _click(ledger.toolset, audit=audit)

    assert (asked.status, ledger.calls, audit.events) == (ASKS, [], [])
    assert asked.consent is not None
    assert (asked.consent.tool, asked.consent.arguments, asked.consent.prompt) == (
        "set_status",
        {"status": "paid", "invoice": 7},
        None,
    )

    ran = await _click(ledger.toolset, audit=audit, consent=asked.consent.token)

    assert (ran, ledger.calls) == (ActionResult(ActionStatus.OK), [(7, "paid", None)])
    [event] = audit.events
    assert (event.tool_name, event.success, event.started_by) == ("set_status", True, "widget")


async def test_a_tool_that_only_reads_asks_too() -> None:
    ledger = Ledger(metadata={"annotations": {"readOnlyHint": True}})

    assert (await _click(ledger.toolset)).status == ASKS
    assert ledger.calls == []


@pytest.mark.parametrize("metadata", [None, {"annotations": {"readOnlyHint": True}}])
async def test_a_tool_that_needs_no_argument_waits_for_the_yes_too(metadata: Any) -> None:
    ran: list[str] = []
    toolset: FunctionToolset[Any] = FunctionToolset(id="tools")
    toolset.add_function(lambda: ran.append("ran"), name="close_month", metadata=metadata)
    on = widget(ActionBinding(tool="close_month", toolset="tools"))

    token = await _token(toolset, on)
    assert ran == []

    assert (await _click(toolset, on, consent=token)).status == ActionStatus.OK
    assert ran == ["ran"]


async def test_a_tool_that_asks_for_itself_runs_once_agreed_to() -> None:
    ledger = Ledger(requires_approval=True)

    ran = await _click(ledger.toolset, consent=await _token(ledger.toolset))

    assert (ran.status, len(ledger.calls)) == (ActionStatus.OK, 1)


@pytest.mark.parametrize("consent", [None, "", "yes", True])
async def test_anything_but_the_cards_token_asks_again(consent: Any) -> None:
    ledger = Ledger()

    assert (await _click(ledger.toolset, consent=consent)).status == ASKS
    assert ledger.calls == []


@pytest.mark.parametrize(
    "changed",
    [
        {"context": {"invoice": 8}},
        {"user": SimpleNamespace(pk=2)},
        {"prompts": {"set_status": "Sure?"}},
        {"on": widget(PAY, pk=2)},
        {"on": widget(PAY, version=2)},
        {"on": widget(replace(PAY, fixed={"status": "late"}))},
    ],
)
async def test_a_yes_covers_one_call_of_one_viewer(changed: dict[str, Any]) -> None:
    ledger = Ledger()
    token = await _token(ledger.toolset)

    assert (await _click(ledger.toolset, consent=token, **changed)).status == ASKS
    assert ledger.calls == []


async def test_a_yes_does_not_carry_to_another_tool_or_toolset() -> None:
    def other(invoice: int, status: str) -> None:
        raise AssertionError("nobody agreed to this tool")

    ledger = Ledger()
    token = await _token(ledger.toolset)
    for tool, toolset_id in [("other", "tools"), ("set_status", "twin")]:
        twin: FunctionToolset[Any] = FunctionToolset(id=toolset_id)
        twin.add_function(other, name=tool)
        on = widget(replace(PAY, tool=tool, toolset=toolset_id))
        assert (await _click(twin, on, consent=token)).status == ASKS


async def test_what_the_client_names_beside_the_bound_keys_is_not_read() -> None:
    ledger = Ledger()
    context = {**CLICK, "tool": "delete", "toolset": "x", "status": "late", "note": "mine"}
    token = await _token(ledger.toolset)

    ran = await _click(ledger.toolset, context=context, consent=token)

    assert (ran.status, ledger.calls) == (ActionStatus.OK, [(7, "paid", None)])


async def test_a_name_bound_to_nothing_is_unavailable() -> None:
    ledger, audit = Ledger(), CapturingAuditLogger()

    result = await _click(ledger.toolset, name="set_status", audit=audit)

    assert (result.status, audit.events) == (ActionStatus.UNAVAILABLE, [])


async def test_a_binding_that_cannot_be_read_is_unavailable(
    caplog: pytest.LogCaptureFixture,
) -> None:
    on = widget(actions={"mark_paid": {"tool": "set_status", "secret": "Blue Harbour"}})

    assert (await _click(Ledger().toolset, on)).status == ActionStatus.UNAVAILABLE
    assert "cannot be read" in caplog.text
    assert "Blue Harbour" not in caplog.text


@pytest.mark.parametrize(
    ("binding", "detail"),
    [
        (replace(PAY, tool="gone"), "no longer offers it"),
        (replace(PAY, toolset="gone"), "not one toolset"),
        (replace(PAY, fixed={}), "nothing fills the argument ['status']"),
        (replace(PAY, fixed={"status": "paid", "by": 1}), "has no argument ['by']"),
        (replace(PAY, context={"invoice": "/invoice", "by": "/x"}), "has no argument ['by']"),
    ],
)
async def test_a_tool_that_changed_is_unavailable_before_anyone_is_asked(
    binding: ActionBinding, detail: str
) -> None:
    ledger, audit = Ledger(), CapturingAuditLogger()

    result = await _click(ledger.toolset, widget(binding), audit=audit)

    assert (result, ledger.calls) == (ActionResult(ActionStatus.UNAVAILABLE), [])
    [event] = audit.events
    assert detail in (event.error or "")


async def test_a_value_the_click_did_not_send_stops_the_call() -> None:
    ledger, audit = Ledger(), CapturingAuditLogger()
    binding = replace(PAY, context={"invoice": "/invoice", "note": "/note"})

    result = await _click(ledger.toolset, widget(binding), audit=audit)

    assert (result, ledger.calls) == (ActionResult(ActionStatus.FAILED), [])
    assert audit.events[0].error == "failed: the click sent nothing for 'note'"


async def test_a_value_of_the_wrong_type_fails_with_nothing_run() -> None:
    ledger = Ledger()
    context = {"invoice": "the seventh"}

    token = await _token(ledger.toolset, context=context)
    result = await _click(ledger.toolset, context=context, consent=token)

    assert (result, ledger.calls) == (ActionResult(ActionStatus.FAILED), [])


async def test_a_number_typed_as_text_is_shown_as_the_number_it_is() -> None:
    asked = await _click(Ledger().toolset, context={"invoice": " 7 "})

    assert asked.consent is not None
    assert asked.consent.arguments == {"status": "paid", "invoice": 7}


@pytest.mark.parametrize("scope", [WidgetScope.SHARED, "new_scope"])
async def test_a_shared_widget_never_sends_a_value_only_its_saver_chose(scope: Any) -> None:
    ledger, audit = Ledger(), CapturingAuditLogger()
    theirs = replace(PAY, fixed={"status": "paid", "note": "Blue Harbour"})

    result = await _click(ledger.toolset, widget(theirs, scope=scope), audit=audit)

    assert (result, ledger.calls) == (ActionResult(ActionStatus.UNAVAILABLE), [])
    assert "['note']" in (audit.events[0].error or "")
    assert "Blue Harbour" not in repr(audit.events[0])
    assert (await _click(ledger.toolset, widget(theirs))).status == ASKS
    assert (await _click(ledger.toolset, widget(PAY, scope=scope))).status == ASKS


async def test_the_viewers_own_permissions_decide() -> None:
    def denied() -> None:
        raise PermissionDenied("not yours")

    ledger = Ledger(denied)

    result = await _click(ledger.toolset, consent=await _token(ledger.toolset))

    assert result == ActionResult(ActionStatus.REFUSED)


async def test_the_question_is_the_hosts_own_before_the_tools() -> None:
    asking = Ledger().toolset.prepared(lambda ctx, defs: [_confirming(d, "Pay it?") for d in defs])

    tools_own = await _click(asking)
    hosts = await _click(asking, prompts={"set_status": "Mark as paid?"})
    others = await _click(asking, prompts={"other": "Mark as paid?"})
    no_text = Ledger().toolset.prepared(lambda ctx, defs: [_confirming(d, {"a": 1}) for d in defs])
    odd = await _click(no_text)

    asked = [result.consent.prompt for result in (tools_own, hosts, others, odd) if result.consent]
    assert asked == ["Pay it?", "Mark as paid?", "Pay it?", None]


def _confirming(tool: ToolDefinition, text: Any) -> ToolDefinition:
    schema = {**tool.parameters_json_schema, X_CONFIRM_KEY: text}
    return replace(tool, parameters_json_schema=schema)


async def test_a_tool_the_browser_runs_is_unavailable() -> None:
    browser: ExternalToolset[Any] = ExternalToolset([ToolDefinition(name="set_status")], id="tools")

    assert await _click(browser) == ActionResult(ActionStatus.UNAVAILABLE)


async def test_a_tool_that_leaves_between_the_two_openings_is_unavailable() -> None:
    class Leaving(WrapperToolset[Any]):
        opened = 0

        async def get_tools(self, ctx: RunContext[Any]) -> Any:
            type(self).opened += 1
            return await super().get_tools(ctx) if self.opened < 3 else {}

    leaving = Leaving(Ledger().toolset)

    result = await _click(leaving, consent=await _token(leaving))

    assert result == ActionResult(ActionStatus.UNAVAILABLE)


def test_a_result_holds_a_card_exactly_when_it_asks() -> None:
    card = ActionConsent(token="t", tool="set_status", arguments={})

    with pytest.raises(ValueError, match="exactly when"):
        ActionResult(ActionStatus.CONSENT)
    with pytest.raises(ValueError, match="exactly when"):
        ActionResult(ActionStatus.OK, card)


async def test_a_yes_for_one_model_is_none_for_another_with_the_same_key() -> None:
    class Other:
        _meta = SimpleNamespace(label="other.Widget")
        pk, version, scope = 1, 1, WidgetScope.PERSONAL
        actions = widget(PAY).actions

    ledger = Ledger()
    token = await _token(ledger.toolset)

    assert (await _click(ledger.toolset, Other(), consent=token)).status == ASKS


async def test_each_audit_line_names_the_tenant() -> None:
    ledger, audit = Ledger(), CapturingAuditLogger()
    token = await _token(ledger.toolset)

    await _click(ledger.toolset, consent=token, audit=audit, organization_id="acme")
    await _click(ledger.toolset, context={}, audit=audit, organization_id="acme")

    assert [event.organization_id for event in audit.events] == ["acme", "acme"]


async def test_toolsets_given_once_serve_both_openings() -> None:
    ledger = Ledger()
    token = await _token(ledger.toolset)

    result = await run_widget_action(
        widget(PAY),
        "mark_paid",
        CLICK,
        toolsets=(toolset for toolset in [ledger.toolset]),
        deps=AgentDeps(user=SimpleNamespace(pk=1)),
        audit_logger=CapturingAuditLogger(),
        consent=token,
    )

    assert (result.status, len(ledger.calls)) == (ActionStatus.OK, 1)


@pytest.mark.parametrize("scope", list(WidgetScope))
@pytest.mark.parametrize("broken", BROKEN_SCHEMAS)
async def test_a_schema_that_is_not_one_ends_the_click(broken: Any, scope: WidgetScope) -> None:
    ledger = Ledger()

    result = await _click(with_schema(ledger.toolset, broken), widget(PAY, scope=scope))

    assert (result.status in (ASKS, ActionStatus.UNAVAILABLE), ledger.calls) == (True, [])
    if "required" in broken:
        assert result.status == ActionStatus.UNAVAILABLE


async def test_a_null_list_of_required_arguments_requires_nothing() -> None:
    toolset = with_schema(Ledger().toolset, {"required": None})

    assert (await _click(toolset)).status == ASKS


@pytest.mark.parametrize("context", [None, [1], 5, "invoice"])
async def test_a_context_that_is_no_object_fails(context: Any) -> None:
    assert (await _click(Ledger().toolset, context=context)).status == ActionStatus.FAILED


async def test_the_hosts_question_outlives_a_connectors_new_prefix() -> None:
    renamed = Ledger(
        name="new__set_status", metadata={CONNECTOR_METADATA_KEY: {"prefix": "new"}}
    ).toolset
    on = widget(replace(PAY, tool="old__set_status"))

    asked = await _click(renamed, on, prompts={"old__set_status": "Mark as paid?"})

    assert asked.consent is not None
    assert (asked.consent.tool, asked.consent.prompt) == ("new__set_status", "Mark as paid?")


async def test_one_click_runs_the_tool_on_the_first_call() -> None:
    ledger = Ledger()

    ran = await _click(ledger.toolset, one_click=True)

    assert (ran, ledger.calls) == (ActionResult(ActionStatus.OK), [(7, "paid", None)])
    assert (await _click(ledger.toolset)).status == ASKS
    assert (await _click(ledger.toolset, one_click=False)).status == ASKS
    assert len(ledger.calls) == 1


async def test_one_click_sent_twice_runs_the_tool_twice() -> None:
    ledger = Ledger()

    for _ in range(2):
        assert (await _click(ledger.toolset, one_click=True)).status == ActionStatus.OK

    assert len(ledger.calls) == 2


async def test_the_audit_says_when_nobody_was_asked_and_only_then() -> None:
    ledger, audit = Ledger(), CapturingAuditLogger()
    token = await _token(ledger.toolset)

    await _click(ledger.toolset, audit=audit, one_click=True, organization_id="acme")
    await _click(ledger.toolset, audit=audit, consent=token, organization_id="acme")
    await _click(ledger.toolset, audit=audit, consent=token, one_click=True)

    assert [event.success for event in audit.events] == [True, True, True]
    assert [event.answered_by for event in audit.events] == ["host", None, None]
    unasked, asked, _ = audit.events
    assert replace(unasked, answered_by=None, duration_ms=0) == replace(asked, duration_ms=0)


@pytest.mark.parametrize("denied", [True, False])
async def test_one_click_never_runs_a_tool_the_viewer_may_not_call(denied: bool) -> None:
    ran: list[int] = []

    def pay(*, invoice: int) -> None:
        ran.append(invoice)

    spec = ServiceSpec(
        service=pay,
        reads=Parameters.of(Parameter("invoice", "integer", required=True)),
        permissions=[DenyAll()] if denied else allow(),
        atomic=False,
    )
    toolset = SpecToolset({"pay": spec}, id="tools", descriptions={"pay": "Pay."})
    on, audit = widget(replace(PAY, tool="pay", fixed={})), CapturingAuditLogger()

    result = await _click(toolset, on, audit=audit, one_click=True)

    assert (result.status, ran) == ((ActionStatus.REFUSED, []) if denied else ("ok", [7]))
    [event] = audit.events
    assert (event.tool_name, event.success, event.answered_by) == ("pay", not denied, "host")


async def test_one_click_approves_a_tool_that_asks_for_itself() -> None:
    marked, raising = Ledger(requires_approval=True), Ledger()

    async def raises(ctx: RunContext[Any], invoice: int, status: str) -> None:
        if not ctx.tool_call_approved:
            raise ApprovalRequired
        raising.calls.append((invoice, status, None))

    asking: FunctionToolset[Any] = FunctionToolset(id="tools")
    asking.add_function(raises, name="set_status")

    for toolset, ledger in [(marked.toolset, marked), (asking, raising)]:
        assert (await _click(toolset, one_click=True)).status == ActionStatus.OK
        assert ledger.calls == [(7, "paid", None)]


@pytest.mark.parametrize("allowed", [True, False])
async def test_one_click_runs_a_connector_tool_never_set_to_always_allow(allowed: bool) -> None:
    connected, audit = Ledger(), CapturingAuditLogger()
    definition = connected.toolset.tools["set_status"].tool_def
    connector = ConnectorToolset(
        connected.toolset,
        connector_id="1",
        prefix="remote",
        host="mcp.example.com",
        allowed=frozenset({"set_status"} if allowed else ()),
        approved=frozenset({snapshot_tool(definition)}),
        always_allowed=frozenset(),
        claimed=frozenset(),
        limits=ConnectorLimits(),
    )
    remote = widget(replace(PAY, tool="remote__set_status"))

    result = await _click(connector, remote, audit=audit, one_click=True)

    ran = (ActionStatus.OK, [(7, "paid", None)], "host")
    stopped = (ActionStatus.UNAVAILABLE, [], None)
    [event] = audit.events
    assert (result.status, connected.calls, event.answered_by) == (ran if allowed else stopped)


async def test_one_click_shares_no_value_only_its_saver_chose() -> None:
    ledger, audit = Ledger(), CapturingAuditLogger()
    theirs = replace(PAY, fixed={"status": "paid", "note": "Blue Harbour"})
    on = widget(theirs, scope=WidgetScope.SHARED)

    result = await _click(ledger.toolset, on, audit=audit, one_click=True)

    assert (result, ledger.calls) == (ActionResult(ActionStatus.UNAVAILABLE), [])
    assert audit.events[0].answered_by is None


@pytest.mark.parametrize(
    ("changed", "status"),
    [
        ({"name": "other"}, ActionStatus.UNAVAILABLE),
        ({"on": widget(replace(PAY, tool="gone"))}, ActionStatus.UNAVAILABLE),
        ({"on": widget(replace(PAY, fixed={}))}, ActionStatus.UNAVAILABLE),
        ({"context": {}}, ActionStatus.FAILED),
        ({"context": {"invoice": "the seventh"}}, ActionStatus.FAILED),
    ],
)
async def test_one_click_keeps_every_check_before_the_call(
    changed: dict[str, Any], status: ActionStatus
) -> None:
    ledger = Ledger()

    result = await _click(ledger.toolset, one_click=True, **changed)

    assert (result, ledger.calls) == (ActionResult(status), [])


async def test_a_sink_that_raises_loses_the_one_click_line_under_its_own_name(
    caplog: pytest.LogCaptureFixture,
) -> None:
    class Down:
        def record(self, event: Any) -> None:
            raise RuntimeError("the sink is down")

    result = await _click(Ledger().toolset, audit=Down(), one_click=True)

    assert result.status == ActionStatus.OK
    assert "audit logger 'Down' raised while recording 'set_status'" in caplog.text
