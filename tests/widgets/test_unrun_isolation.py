from __future__ import annotations

import threading
from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass, fields, replace
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic_ai import RunContext, Tool
from pydantic_ai.tools import ToolDefinition
from pydantic_ai.toolsets import FunctionToolset, ToolsetTool, WrapperToolset

from django_spec_agents import AgentDeps
from django_spec_agents.widgets.actions.run_widget_action import run_widget_action
from django_spec_agents.widgets.actions.types.action_binding import ActionBinding
from django_spec_agents.widgets.offered_tools import offered_tools
from django_spec_agents.widgets.replay_tool_call import replay_tool_call
from django_spec_agents.widgets.types.replay_call import ReplayCall
from django_spec_agents.widgets.types.replay_mode import ReplayMode
from tests.policy.audit.capturing_audit_logger import CapturingAuditLogger
from tests.widgets.actions.utils import widget
from tests.widgets.compiler.utils import READ
from tests.widgets.test_unrun_context import VIEWER
from tests.widgets.test_unrun_hooks import _Hook, _Session

ANY_OBJECT = {"type": "object", "properties": {"filters": {"type": "object"}}}


def _finder(ran: list[dict[str, Any]], metadata: dict[str, Any] | None = READ) -> Any:
    """A toolset whose tool takes `filters` under a schema pydantic never copies."""

    def find(filters: Any) -> int:
        ran.append(dict(filters))
        return 1

    tool = Tool.from_schema(find, "find", "Find rows", ANY_OBJECT)
    tool.metadata = metadata
    return FunctionToolset([tool], id="own")


def _owned(ctx: Any, args: dict[str, Any]) -> dict[str, Any]:
    args["filters"].setdefault("owner", ctx.deps.user.pk)
    return args


def _viewer(pk: int) -> AgentDeps[Any]:
    return AgentDeps(user=SimpleNamespace(pk=pk))


async def test_a_hook_that_edits_a_nested_argument_leaves_the_saved_call_as_it_was() -> None:
    ran: list[dict[str, Any]] = []
    call = ReplayCall("own", "find", {"filters": {"open": True}})
    audit = CapturingAuditLogger()

    for pk in (1, 2):
        await replay_tool_call(
            [_finder(ran)],
            call,
            _viewer(pk),
            capabilities=[_Hook(before=_owned)],
            mode=ReplayMode.REFRESH,
            audit_logger=audit,
        )

    assert [one["owner"] for one in ran] == [1, 2]
    assert call.arguments == {"filters": {"open": True}}
    assert '"owner": 2' in audit.events[-1].arguments_repr


async def test_a_hook_that_edits_a_nested_argument_leaves_the_widgets_button_as_it_was() -> None:
    ran: list[dict[str, Any]] = []
    saved = widget(ActionBinding(tool="find", toolset="own", fixed={"filters": {"open": True}}))
    before = deepcopy(saved.actions)

    for pk in (1, 2):
        result = await run_widget_action(
            saved,
            "mark_paid",
            {},
            toolsets=[_finder(ran, None)],
            capabilities=[_Hook(before=_owned)],
            deps=_viewer(pk),
            audit_logger=CapturingAuditLogger(),
            one_click=True,
        )
        assert result.status == "ok"

    assert [one["owner"] for one in ran] == [1, 2]
    assert saved.actions == before


async def test_a_call_whose_arguments_cannot_be_copied_fails_and_never_raises() -> None:
    ran: list[dict[str, Any]] = []
    call = ReplayCall("own", "find", {"filters": {"lock": threading.Lock()}})
    _Session.ended.clear()

    result = await replay_tool_call(
        [_Session(_finder(ran))],
        call,
        VIEWER,
        mode=ReplayMode.REFRESH,
        audit_logger=CapturingAuditLogger(),
    )

    assert (result.status, ran) == ("failed", [])
    assert _Session.ended == [None]


LOCKED = {**READ, "lock": threading.Lock()}


@pytest.mark.parametrize(
    ("given", "passed"), [([], True), ([_Hook()], False)], ids=["no capability", "a harmless one"]
)
async def test_a_tool_whose_metadata_cannot_be_copied_is_still_offered(
    given: list[Any], passed: bool
) -> None:
    ran: list[dict[str, Any]] = []
    toolset = _finder(ran, LOCKED)

    result = await replay_tool_call(
        [toolset],
        ReplayCall("own", "find", {"filters": {}}),
        VIEWER,
        capabilities=given,
        mode=ReplayMode.REFRESH,
        audit_logger=CapturingAuditLogger(),
    )
    offered = await offered_tools([toolset], given, {"find"}, VIEWER)

    assert (result.status, ran) == ("ok", [{}])
    assert list(offered) == ["find"]
    declared, prepared, wrapped = offered["find"][1]
    assert prepared.metadata["lock"] is wrapped.metadata["lock"] is LOCKED["lock"]
    assert (prepared is declared) is passed


@dataclass
class _Declares(WrapperToolset[Any]):
    """Lists `find` under one definition that every call shares, as a server's registry does."""

    declared: ToolDefinition

    async def get_tools(self, ctx: RunContext[Any]) -> dict[str, ToolsetTool[Any]]:
        tools = await super().get_tools(ctx)
        return {name: replace(tool, tool_def=self.declared) for name, tool in tools.items()}


def _annotated() -> dict[str, Any]:
    """`annotations`, which the lowest pydantic-ai this package allows does not have."""
    if "annotations" not in {field.name for field in fields(ToolDefinition)}:
        pytest.skip("this pydantic-ai has no annotations on a tool")
    from pydantic_ai.tools import ToolAnnotations  # noqa: PLC0415 - absent at the lowest pydantic-ai

    return {"annotations": ToolAnnotations(read_only=True)}


@pytest.mark.parametrize(
    ("declares", "edit"),
    [
        (lambda: {}, lambda tool: tool.parameters_json_schema["properties"].clear()),
        (lambda: {}, lambda tool: tool.metadata["annotations"].clear()),
        (
            lambda: {"return_schema": {"type": "object", "properties": {"rows": {}}}},
            lambda tool: tool.return_schema["properties"].clear(),
        ),
        (
            lambda: {"metadata": {**READ, "teams": {"books"}}},
            lambda tool: tool.metadata["teams"].clear(),
        ),
        (
            lambda: {"metadata": {**READ, "rules": (["books"],)}},
            lambda tool: tool.metadata["rules"][0].clear(),
        ),
        (_annotated, lambda tool: setattr(tool.annotations, "read_only", False)),
    ],
    ids=["parameters", "metadata", "return schema", "a set", "a list in a tuple", "annotations"],
)
async def test_a_hook_that_edits_a_definition_in_place_leaves_the_toolsets_own_as_it_was(
    declares: Callable[[], dict[str, Any]], edit: Callable[[Any], None]
) -> None:
    edited: list[str] = []
    own = {"parameters_json_schema": deepcopy(ANY_OBJECT), "metadata": deepcopy(READ)}
    declared = ToolDefinition(name="find", **{**own, **declares()})
    before = deepcopy(declared)

    def prepare(tool: ToolDefinition) -> ToolDefinition:
        edit(tool)
        edited.append(tool.name)
        return tool

    toolset = _Declares(_finder([]), declared)
    await offered_tools([toolset], [_Hook(prepare)], {"find"}, VIEWER)

    assert edited == ["find"]
    assert declared == before
