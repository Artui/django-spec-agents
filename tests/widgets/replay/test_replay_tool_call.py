from __future__ import annotations

import datetime
import sys
from collections.abc import Callable
from dataclasses import dataclass, replace
from types import SimpleNamespace
from typing import Any
from unittest import mock

import pytest
from django.core.exceptions import PermissionDenied
from django_service_specs import Impersonating
from pydantic import BaseModel, Field
from pydantic_ai import ApprovalRequired, RunContext, ToolReturn
from pydantic_ai.messages import ModelRequest
from pydantic_ai.tools import ToolDefinition
from pydantic_ai.toolsets import (
    AbstractToolset,
    ApprovalRequiredToolset,
    CombinedToolset,
    DynamicToolset,
    ExternalToolset,
    FunctionToolset,
    WrapperToolset,
)

from django_spec_agents import AgentDeps, ToolGuard, ToolGuardConfig, ToolRegistry
from django_spec_agents.types.connector_metadata_key import CONNECTOR_METADATA_KEY
from django_spec_agents.types.self_gated_metadata_key import SELF_GATED_METADATA_KEY
from django_spec_agents.types.x_destructive_key import X_DESTRUCTIVE_KEY
from django_spec_agents.widgets.actions.run_widget_action import run_widget_action
from django_spec_agents.widgets.replay_tool_call import replay_tool_call
from django_spec_agents.widgets.types.replay_call import ReplayCall
from django_spec_agents.widgets.types.replay_mode import ReplayMode
from django_spec_agents.widgets.types.replay_result import ReplayResult
from django_spec_agents.widgets.types.replay_status import ReplayStatus
from django_spec_agents.widgets.utils import is_denial
from tests.policy.audit.capturing_audit_logger import CapturingAuditLogger
from tests.widgets.actions.utils import CLICK, PAY, Ledger, widget

READ = {"annotations": {"readOnlyHint": True}}
_CONSENTED: dict[str, Any] = {"mode": ReplayMode.ACTION, "consent": True}


class _Tools:
    """A function toolset of one tool, which keeps every context it was called with."""

    def __init__(
        self,
        answer: Callable[[RunContext[Any]], Any] = lambda ctx: "answer",
        metadata: dict[str, Any] | None = READ,
        id: str = "tools",
    ) -> None:
        self.calls: list[RunContext[Any]] = []

        async def read(ctx: RunContext[Any]) -> Any:
            self.calls.append(ctx)
            return answer(ctx)

        self.toolset: FunctionToolset[Any] = FunctionToolset(id=id)
        self.toolset.add_function(read, metadata=metadata)


async def _replay(
    *toolsets: AbstractToolset[Any], name: str = "read", audit: Any = None, **options: Any
) -> ReplayResult:
    call = options.pop("call", ReplayCall("tools", name))
    return await replay_tool_call(
        toolsets,
        call,
        AgentDeps(user="viewer"),
        **{
            "mode": ReplayMode.REFRESH,
            "audit_logger": audit or CapturingAuditLogger(),
            **options,
        },
    )


async def test_the_context_is_the_viewers_and_holds_no_model_that_answers() -> None:
    tools = _Tools()

    assert await _replay(tools.toolset) == ReplayResult(ReplayStatus.OK, "answer")

    [ctx] = tools.calls
    assert (ctx.deps.user, ctx.tool_name, ctx.tool_call_approved) == ("viewer", "read", False)
    assert (ctx.tool_call_id or "").startswith("widget-")
    assert (ctx.model.system, ctx.model.model_name) == ("widget-replay", "none")
    with pytest.raises(RuntimeError, match="no model to ask"):
        await ctx.model.request([ModelRequest(parts=[])], None, mock.Mock())


async def test_the_audit_line_names_whom_an_impersonated_replay_was_for() -> None:
    audit, subject = CapturingAuditLogger(), SimpleNamespace(pk=42)
    tools = _Tools(answer=lambda ctx: setattr(subject, "pk", None), metadata=None)
    deps = AgentDeps(user="staff", principal=Impersonating("staff", subject))
    action: dict[str, Any] = {**_CONSENTED, "audit_logger": audit}

    refused = await replay_tool_call(
        [tools.toolset], ReplayCall("tools", "read"), deps, **{**action, "consent": False}
    )
    ran = await replay_tool_call([tools.toolset], ReplayCall("tools", "read"), deps, **action)

    assert (refused.status, ran.status) == (ReplayStatus.REFUSED, ReplayStatus.OK)
    assert subject.pk is None
    assert [e.impersonated for e in audit.events] == [("user", "42"), ("user", "42")]
    assert [e.chain for e in audit.events] == [None, None]


@pytest.mark.parametrize("bound", ["set_status", "gone"], ids=["runs", "fails-before-its-tool"])
async def test_the_audit_line_names_whom_an_impersonated_click_was_for(bound: str) -> None:
    audit = CapturingAuditLogger()

    await run_widget_action(
        widget(replace(PAY, tool=bound)),
        "mark_paid",
        CLICK,
        toolsets=[Ledger().toolset],
        deps=AgentDeps(user="staff", principal=Impersonating("staff", "ana")),
        audit_logger=audit,
        one_click=True,
    )

    [event] = audit.events
    assert (event.success, event.impersonated) == (bound == "set_status", ("user", "ana"))


async def test_a_mode_no_one_knows_grants_what_a_refresh_does() -> None:
    tools = _Tools(metadata=None)

    result = await _replay(tools.toolset, mode="actions", consent=True)

    assert (result.status, tools.calls) == (ReplayStatus.REFUSED, [])


async def test_consent_is_true_and_not_merely_truthy() -> None:
    tools = _Tools(metadata=None)

    result = await _replay(tools.toolset, mode=ReplayMode.ACTION, consent="false")

    assert (result.status, tools.calls) == (ReplayStatus.REFUSED, [])


async def test_consent_reaches_a_tool_behind_an_approval_wrapper() -> None:
    tools = _Tools()
    gated = ApprovalRequiredToolset(tools.toolset)

    assert (await _replay(gated)).status == ReplayStatus.REFUSED
    assert tools.calls == []

    assert (await _replay(gated, **_CONSENTED)).status == ReplayStatus.OK
    assert tools.calls[0].tool_call_approved is True


@pytest.mark.parametrize(
    "metadata",
    [
        None,
        {},
        {"annotations": None},
        {"annotations": {}},
        {"annotations": ["readOnlyHint"]},
        {"annotations": {"readOnlyHint": 1, "destructiveHint": False}},
    ],
)
async def test_only_a_stated_read_only_hint_is_one(metadata: dict[str, Any] | None) -> None:
    tools = _Tools(metadata=metadata)

    assert (await _replay(tools.toolset)).status == ReplayStatus.REFUSED
    assert tools.calls == []


async def test_a_read_only_hint_beside_a_destructive_stamp_is_not_believed() -> None:
    tools = _Tools()
    stamped = tools.toolset.prepared(
        lambda ctx, defs: [
            _replaced(d, parameters_json_schema={X_DESTRUCTIVE_KEY: True}) for d in defs
        ]
    )

    assert (await _replay(stamped)).status == ReplayStatus.REFUSED
    assert tools.calls == []


def _replaced(tool_def: ToolDefinition, **fields: Any) -> ToolDefinition:
    return replace(tool_def, **fields)


async def test_a_read_a_toolset_offers_as_unapproved_is_not_refreshed() -> None:
    tools = _Tools()
    asks = tools.toolset.prepared(lambda ctx, defs: [_replaced(d, kind="unapproved") for d in defs])

    assert (await _replay(asks)).status == ReplayStatus.REFUSED
    assert tools.calls == []


async def test_a_self_gated_tool_is_not_refreshed_whatever_the_host_names() -> None:
    tools = _Tools(metadata={SELF_GATED_METADATA_KEY: True})

    result = await _replay(tools.toolset, read_only_tools=["read"])

    assert (result.status, tools.calls) == (ReplayStatus.REFUSED, [])


async def test_the_hosts_guard_holds_a_read_it_names() -> None:
    tools = _Tools()
    config = ToolGuardConfig(require_approval=frozenset({"read"}))
    guard = ToolGuard(ToolRegistry(), config=config)

    assert (await _replay(tools.toolset, guard=guard)).status == ReplayStatus.REFUSED
    assert tools.calls == []
    idle = ToolGuard(ToolRegistry(), config=ToolGuardConfig())
    assert (await _replay(tools.toolset, guard=idle)).status == ReplayStatus.OK


async def test_a_wrapper_above_the_toolset_still_decides_what_is_offered() -> None:
    tools, other = _Tools(), _Tools(id="other")
    hidden = tools.toolset.filtered(lambda ctx, tool_def: ctx.deps.user != "viewer")
    prefixed = tools.toolset.prefixed("acme")

    assert (await _replay(hidden, other.toolset)).status == ReplayStatus.UNAVAILABLE
    assert (await _replay(prefixed, other.toolset)).status == ReplayStatus.UNAVAILABLE
    assert (await _replay(prefixed, other.toolset, name="acme_read")).status == ReplayStatus.OK
    assert (len(tools.calls), other.calls) == (1, [])


async def test_a_name_another_toolset_offers_is_never_called_in_its_place() -> None:
    other = _Tools(id="other")
    both = CombinedToolset([FunctionToolset(id="tools"), other.toolset])

    assert (await _replay(WrapperToolset(both))).status == ReplayStatus.UNAVAILABLE
    assert other.calls == []


async def test_a_toolset_built_at_each_step_is_built_for_the_viewer() -> None:
    tools = _Tools()
    built: list[str] = []

    def build(ctx: RunContext[Any]) -> AbstractToolset[Any]:
        built.append(ctx.deps.user)
        return tools.toolset

    result = await _replay(DynamicToolset(build, id="tools"))

    assert (result.status, built) == (ReplayStatus.OK, ["viewer"])


@pytest.mark.parametrize("count", [0, 2])
async def test_an_id_no_single_toolset_has_is_unavailable(count: int) -> None:
    held = [_Tools() for _ in range(count)]
    audit = CapturingAuditLogger()

    result = await _replay(*(tools.toolset for tools in held), audit=audit)

    assert result == ReplayResult(ReplayStatus.UNAVAILABLE)
    assert [tools.calls for tools in held] == [[]] * count
    assert len(audit.events) == 1


async def test_a_call_saved_without_a_toolset_id_matches_no_toolset() -> None:
    calls: list[str] = []
    nameless: FunctionToolset[Any] = FunctionToolset()
    nameless.add_function(lambda: calls.append("read"), name="read", metadata=READ)

    result = await _replay(nameless, call=ReplayCall(None, "read"))

    assert (result.status, calls) == (ReplayStatus.UNAVAILABLE, [])


async def test_a_browsers_tool_is_neither_run_nor_audited() -> None:
    audit = CapturingAuditLogger()
    frontend = ExternalToolset([ToolDefinition(name="read")], id="tools")
    here = _Tools()

    listed = await _replay(frontend, audit=audit)
    saved = await _replay(
        here.toolset, call=ReplayCall("tools", "read", side="client"), audit=audit
    )

    assert listed == saved == ReplayResult(ReplayStatus.CLIENT)
    assert (audit.events, here.calls) == ([], [])


class _Row(BaseModel):
    """A row whose wire name is not its Python one."""

    owner_id: int = Field(serialization_alias="ownerId")


async def test_the_value_is_what_the_model_would_have_been_sent() -> None:
    row = ToolReturn(return_value=[_Row(owner_id=7)], metadata={"private": "saver"})

    result = await _replay(_Tools(lambda ctx: row).toolset)

    assert result == ReplayResult(ReplayStatus.OK, [{"ownerId": 7}])


async def test_a_value_no_json_holds_is_a_failure() -> None:
    result = await _replay(_Tools(lambda ctx: object()).toolset)

    assert result == ReplayResult(ReplayStatus.FAILED)


@pytest.mark.parametrize("wait", [False, True])
async def test_a_tools_own_argument_check_runs_before_it(wait: bool) -> None:
    calls: list[int] = []

    def read(ctx: RunContext[Any], size: int) -> int:
        calls.append(size)
        return size

    def check(ctx: RunContext[Any], size: int) -> None:
        if size > 5:
            raise ApprovalRequired

    async def check_later(ctx: RunContext[Any], size: int) -> None:
        check(ctx, size)

    toolset: FunctionToolset[Any] = FunctionToolset(id="tools")
    toolset.add_function(read, metadata=READ, args_validator=check_later if wait else check)

    audit = CapturingAuditLogger()

    async def replay(size: Any) -> ReplayResult:
        call = ReplayCall("tools", "read", {"size": size})
        return await _replay(toolset, call=call, audit=audit)

    small, large, wrong = await replay("3"), await replay(9), await replay("many")

    assert small == ReplayResult(ReplayStatus.OK, 3)
    assert (large.status, wrong.status) == (ReplayStatus.REFUSED, ReplayStatus.FAILED)
    assert calls == [3]
    recorded = [event.arguments_repr for event in audit.events]
    assert recorded == ['{"size": 3}', '{"size": 9}', '{"size": "many"}']


async def test_a_call_that_breaks_is_audited_with_what_the_tool_received() -> None:
    def read(ctx: RunContext[Any], size: int) -> int:
        return size // 0

    toolset: FunctionToolset[Any] = FunctionToolset(id="tools")
    toolset.add_function(read, metadata=READ)
    audit = CapturingAuditLogger()

    call = ReplayCall("tools", "read", {"size": "3"})

    assert (await _replay(toolset, call=call, audit=audit)).status == ReplayStatus.FAILED
    assert audit.events[0].arguments_repr == '{"size": 3}'


@dataclass
class _Door(WrapperToolset[Any]):
    """A toolset whose session cannot be opened, or cannot be closed."""

    breaks: str = ""

    async def __aenter__(self) -> Any:
        if self.breaks == "opening":
            raise RuntimeError("no session")
        return self

    async def __aexit__(self, *args: Any) -> None:
        if self.breaks == "closing":
            raise RuntimeError("the session broke")


async def test_a_session_that_will_not_open_is_a_failure() -> None:
    tools, audit = _Tools(), CapturingAuditLogger()

    result = await _replay(_Door(tools.toolset, breaks="opening"), audit=audit)

    assert (result, tools.calls) == (ReplayResult(ReplayStatus.FAILED), [])
    assert [event.error for event in audit.events] == ["failed: RuntimeError: no session"]


async def test_a_session_that_will_not_close_keeps_what_the_call_answered(
    caplog: pytest.LogCaptureFixture,
) -> None:
    result = await _replay(_Door(_Tools().toolset, breaks="closing"))

    assert result == ReplayResult(ReplayStatus.OK, "answer")
    assert "after a replay failed" in caplog.text


async def test_an_audit_logger_that_raises_loses_only_its_line(
    caplog: pytest.LogCaptureFixture,
) -> None:
    audit = mock.Mock()
    audit.record.side_effect = RuntimeError("the sink is down")

    assert (await _replay(_Tools().toolset, audit=audit)).status == ReplayStatus.OK
    assert "event dropped" in caplog.text


def test_only_an_ok_result_carries_a_value() -> None:
    assert ReplayResult(ReplayStatus.OK).value is None
    with pytest.raises(ValueError, match="refused result carries no value"):
        ReplayResult(ReplayStatus.REFUSED, "the saver's row")


def test_djangos_denial_is_one_where_the_kernel_is_not_installed() -> None:
    with mock.patch.dict(sys.modules, {"django_service_specs": None}):
        assert is_denial(PermissionDenied())
        assert not is_denial(RuntimeError())


async def test_a_tool_taking_date_keys_runs_once_and_is_audited_once() -> None:
    ran: list[dict[datetime.date, int]] = []

    def tally(m: dict[datetime.date, int]) -> str:
        ran.append(m)
        return "tallied"

    toolset: FunctionToolset[Any] = FunctionToolset(id="tools")
    toolset.add_function(tally)
    audit = CapturingAuditLogger()
    call = ReplayCall("tools", "tally", {"m": {"2025-01-02": 1, "2024-12-31": 2}})

    result = await _replay(toolset, name="tally", call=call, audit=audit, **_CONSENTED)

    assert result == ReplayResult(ReplayStatus.OK, "tallied")
    assert ran == [{datetime.date(2025, 1, 2): 1, datetime.date(2024, 12, 31): 2}]
    [event] = audit.events
    assert (event.tool_name, event.success) == ("tally", True)
    assert event.arguments_repr == '{"m": {"2024-12-31": 2, "2025-01-02": 1}}'


def _raise(error: Exception) -> Callable[[Any], Any]:
    def answer(ctx: Any) -> Any:
        raise error

    return answer


@pytest.mark.parametrize(
    ("answer", "options", "clearance"),
    [
        (lambda ctx: "answer", {}, "not_needed"),
        (lambda ctx: "answer", _CONSENTED, "approved"),
        (_raise(RuntimeError("no")), {}, "not_needed"),
        (_raise(RuntimeError("no")), _CONSENTED, "approved"),
        (_raise(ApprovalRequired()), {}, None),
        (lambda ctx: "answer", {"mode": ReplayMode.ACTION}, "not_needed"),
        (lambda ctx: "answer", {"name": "gone"}, None),
        (lambda ctx: "answer", {"call": ReplayCall("elsewhere", "read")}, None),
    ],
    ids=[
        "a-read",
        "an-agreed-call",
        "a-read-that-fails",
        "an-agreed-call-that-fails",
        "a-tool-that-asks-for-itself",
        "a-read-no-one-agreed-to",
        "no-such-tool",
        "no-such-toolset",
    ],
)
async def test_the_audit_line_says_how_a_replay_was_cleared(
    answer: Any, options: dict[str, Any], clearance: str | None
) -> None:
    audit = CapturingAuditLogger()

    await _replay(_Tools(answer).toolset, audit=audit, **options)

    assert [event.clearance for event in audit.events] == [clearance]


async def test_a_tool_with_its_own_value_under_the_connector_key_replays_and_is_audited() -> None:
    audit = CapturingAuditLogger()
    tools = _Tools(metadata={**READ, CONNECTOR_METADATA_KEY: "crm"})

    result = await _replay(tools.toolset, audit=audit)

    assert result == ReplayResult(ReplayStatus.OK, "answer")
    [event] = audit.events
    assert (event.connector_id, event.connector_host) == (None, None)
    assert (event.success, event.clearance) == (True, "not_needed")


async def test_a_tool_with_its_own_value_under_the_connector_key_is_no_renamed_connectors() -> None:
    tools = _Tools(metadata={**READ, CONNECTOR_METADATA_KEY: "crm"})

    assert (await _replay(tools.toolset, name="old__read")).status == ReplayStatus.UNAVAILABLE


async def test_a_write_no_one_agreed_to_is_recorded_as_cleared_by_nobody() -> None:
    audit = CapturingAuditLogger()

    result = await _replay(_Tools(metadata=None).toolset, audit=audit)

    assert result.status == ReplayStatus.REFUSED
    assert [event.clearance for event in audit.events] == [None]


async def test_the_audit_line_names_the_viewer_the_tool_was_about_to_delete() -> None:
    audit, viewer = CapturingAuditLogger(), SimpleNamespace(pk=7)
    tools = _Tools(answer=lambda ctx: setattr(viewer, "pk", None))

    await replay_tool_call(
        [tools.toolset],
        ReplayCall("tools", "read"),
        AgentDeps(user=viewer),
        mode=ReplayMode.REFRESH,
        audit_logger=audit,
    )

    assert viewer.pk is None
    assert [event.user_id for event in audit.events] == ["7"]


async def test_a_click_run_with_nobody_asked_names_the_host_beside_its_approval() -> None:
    audit = CapturingAuditLogger()

    await run_widget_action(
        widget(PAY),
        "mark_paid",
        CLICK,
        toolsets=[Ledger().toolset],
        deps=AgentDeps(user=SimpleNamespace(pk=7)),
        audit_logger=audit,
        one_click=True,
    )

    [event] = audit.events
    assert (event.clearance, event.answered_by, event.user_id) == ("approved", "host", "7")
