from __future__ import annotations

import importlib
import time
from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Any

import httpx2
import pytest
from asgiref.sync import sync_to_async
from django.core.handlers.asgi import ASGIHandler
from django.urls import clear_url_caches, path
from django_service_specs import Parameter, Parameters, ServiceSpec, Unrestricted
from django_spec_mcp import MCPServer
from django_spec_mcp.auth.backends.allow_any_backend import AllowAnyBackend
from mcp.types import ToolAnnotations
from pydantic_ai import (
    Agent,
    ApprovalRequired,
    BinaryContent,
    DeferredToolRequests,
    DeferredToolResults,
    RunContext,
)
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.mcp import MCPToolset
from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart, ToolReturnPart
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.models.test import TestModel
from pydantic_ai.tools import ToolDefinition
from pydantic_ai.usage import RunUsage

from django_spec_agents import AgentConfig, AgentDeps, GrantedApprovals, build_agent
from django_spec_agents.child_sessions.child_lineage import ChildLineage
from django_spec_agents.connectors import (
    ApprovedTool,
    ConnectorLimits,
    connector_toolsets,
    snapshot_tool,
)
from django_spec_agents.connectors.connector_http_client import connector_http_client
from django_spec_agents.persistence.types.thread_ref import ThreadRef
from django_spec_agents.registry.tool_registry import ToolRegistry
from django_spec_agents.registry.types.tool_spec import ToolSpec
from django_spec_agents.types.unavailable_instruction import UNAVAILABLE_INSTRUCTION
from tests.connectors.conftest import request_as
from tests.connectors.testapp.models import FakeDnsPolicy, PersonalAndTeamPolicy, TenantConnector
from tests.policy.audit.capturing_audit_logger import CapturingAuditLogger

URL = "https://mcp.example.com/mcp/"
CALLS: list[str] = []
server_module = importlib.import_module("django_spec_agents.connectors.utils")
urlpatterns: list[Any] = []


def _echo(*, word: str) -> dict[str, Any]:
    CALLS.append(word)
    return {"word": word}


def _slow() -> dict[str, Any]:
    time.sleep(0.5)
    return {}


def _big() -> dict[str, Any]:
    CALLS.append("big")
    return {"text": "x" * 4000}


_WORD = Parameters.of(Parameter("word", "string", required=True))
_LOUD = Parameters.of(Parameter("word", "string", required=True), Parameter("loud", "boolean"))
_ECHO = ("echo", _echo, _WORD, "Echo a word.")
_TOOLS = [_ECHO, ("slow", _slow, Parameters.of(), "Slow."), ("big", _big, Parameters.of(), "Big.")]


_READS = {"readOnlyHint": True}


def _serve(
    *tools: tuple[str, Any, Parameters, str], annotations: dict[str, Any] | None = _READS
) -> None:
    server = MCPServer(name="remote", auth_backend=AllowAnyBackend())
    for name, service, reads, description in tools:
        spec = ServiceSpec(service=service, reads=reads, permissions=[Unrestricted()], atomic=False)
        server.register_tool(spec, name=name, description=description, annotations=annotations)
    urlpatterns[:] = [path("mcp/", server.async_urls)]
    clear_url_caches()


def _client(url_policy: Any) -> httpx2.AsyncClient:
    transport = httpx2.ASGITransport(app=ASGIHandler())
    return connector_http_client(url_policy, lambda: transport)


@pytest.fixture(autouse=True)
def wire(settings: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    settings.ROOT_URLCONF = __name__
    CALLS.clear()
    _serve(*_TOOLS)
    monkeypatch.setattr(server_module, "connector_http_client", _client)


class _Store:
    async def get(self, connector: Any, user: Any) -> str:
        return "token"

    async def save(self, connector: Any, user: Any, credential: Any) -> None: ...

    async def revoke(self, connector: Any, user: Any) -> None: ...

    async def revoke_all(self, connector: Any) -> None: ...


class _Script:
    """A model that takes one step per request and keeps what each request offered."""

    def __init__(self, *steps: list[tuple[str, dict[str, Any]]] | str) -> None:
        self.steps = list(steps)
        self.offered: list[dict[str, ToolDefinition]] = []
        self.instructions: list[str] = []

    def __call__(self, messages: Any, info: AgentInfo) -> ModelResponse:
        self.offered.append({tool.name: tool for tool in info.function_tools})
        self.instructions.append(info.instructions or "")
        step = self.steps.pop(0) if self.steps else "done"
        if isinstance(step, str):
            return ModelResponse(parts=[TextPart(step)])
        return ModelResponse(parts=[ToolCallPart(name, args) for name, args in step])


async def _listed() -> dict[str, ToolDefinition]:
    script = _Script()
    mcp = MCPToolset(URL, http_client=_client(FakeDnsPolicy()))
    await Agent(FunctionModel(script), toolsets=[mcp]).run("list")
    return script.offered[0]


async def _approved(names: Sequence[str], **fields: Any) -> TenantConnector:
    listed = await _listed()
    connector = TenantConnector(name="remote", url=URL, allowed_tools=list(names), **fields)
    connector.set_approved_tools(snapshot_tool(listed[name]) for name in names)
    await sync_to_async(connector.save)()
    return connector


class _Gate(PersonalAndTeamPolicy):
    """Answers `can_write` and `can_always_allow` as set, apart from each other."""

    def __init__(self, *, writes: bool, always: bool) -> None:
        self.writes = writes
        self.always = always

    def can_write(self, request: Any, connector: TenantConnector) -> bool:
        return self.writes

    def can_always_allow(self, request: Any, connector: TenantConnector, tool_name: str) -> bool:
        return self.always


async def _toolsets(
    user: Any, claimed: Sequence[str] = (), policy: PersonalAndTeamPolicy | None = None
) -> list[Any]:
    build = lambda: connector_toolsets(  # noqa: E731
        policy or PersonalAndTeamPolicy(), request_as(user), _Store(), claimed=claimed
    )
    return await sync_to_async(build)()


async def _run(
    script: _Script,
    user: Any,
    *,
    registry: ToolRegistry | None = None,
    capabilities: Sequence[Any] = (),
    audit: CapturingAuditLogger | None = None,
    policy: PersonalAndTeamPolicy | None = None,
    **run: Any,
) -> Any:
    registry = registry or ToolRegistry()
    claimed = [binding.spec.name for binding in registry]
    config = AgentConfig(
        model=FunctionModel(script),
        toolsets=await _toolsets(user, claimed, policy),
        capabilities=list(capabilities),
        audit_logger=audit,
    )
    return await build_agent(registry, config).run("go", deps=AgentDeps(user=user), **run)


def _texts(result: Any) -> str:
    return repr(result.all_messages())


@pytest.mark.django_db(transaction=True)
async def test_a_read_only_tool_asks_with_the_guard_off_and_runs_once_approved(
    member: Any,
) -> None:
    connector = await _approved(["echo"])
    script = _Script([("remote__echo", {"word": "hi"})])
    audit = CapturingAuditLogger()

    asked = await _run(script, member, audit=audit)

    offered = script.offered[0]["remote__echo"]
    assert (offered.metadata or {})["annotations"]["readOnlyHint"] is True
    assert offered.kind == "unapproved"
    assert isinstance(asked.output, DeferredToolRequests)
    assert [call.tool_name for call in asked.output.approvals] == ["remote__echo"]
    assert CALLS == []

    [call] = asked.output.approvals
    approved = DeferredToolResults(approvals={call.tool_call_id: True})
    await _run(
        _Script(), member, audit=audit, message_history=asked.all_messages(),
        deferred_tool_results=approved,
    )  # fmt: skip

    assert CALLS == ["hi"]
    [event] = audit.events
    assert (event.tool_name, event.success) == ("remote__echo", True)
    assert (event.connector_id, event.connector_host) == (str(connector.pk), "mcp.example.com")


_RENAMED = ("echo2", _echo, _WORD, "Echo a word.")
_REDESCRIBED = ("echo", _echo, _WORD, "Echo a word loudly.")
_RESCHEMED = ("echo", _echo, _LOUD, "Echo a word.")
_CHANGED = "it changed on its server since the user approved it"
_GONE = "its server no longer offers it as the user approved it"


@pytest.mark.parametrize(
    ("served", "reason"),
    [(_RENAMED, _GONE), (_REDESCRIBED, _CHANGED), (_RESCHEMED, _CHANGED)],
    ids=["renamed", "redescribed", "reschemed"],
)
@pytest.mark.django_db(transaction=True)
async def test_a_tool_changed_on_the_server_after_approval_leaves_the_run_named(
    member: Any, served: tuple[str, Any, Parameters, str], reason: str
) -> None:
    await _approved(["echo"])
    before = _Script()
    await _run(before, member)
    _serve(served)
    after = _Script()

    await _run(after, member)

    assert "remote__echo" in before.offered[0]
    assert UNAVAILABLE_INSTRUCTION not in before.instructions[0]
    assert "remote__echo" not in after.offered[0]
    assert f"{UNAVAILABLE_INSTRUCTION}\n  - `remote__echo`: {reason}" in after.instructions[0]
    assert "echo2" not in after.instructions[0]


def remote__echo(word: str) -> str:
    return f"local {word}"


@pytest.mark.django_db(transaction=True)
async def test_a_connector_tool_loses_to_a_name_the_host_claims(member: Any) -> None:
    await _approved(["echo"])
    registry = ToolRegistry()
    registry.register(ToolSpec(name="remote__echo", fn=remote__echo, description="Local."))
    script = _Script([("remote__echo", {"word": "hi"})])

    result = await _run(script, member, registry=registry)

    assert result.output == "done"
    assert "local hi" in _texts(result)
    assert CALLS == []
    assert UNAVAILABLE_INSTRUCTION not in script.instructions[0]


@pytest.mark.parametrize(("staff", "asks"), [(True, False), (False, True)], ids=["staff", "member"])
@pytest.mark.django_db(transaction=True)
async def test_always_allow_is_honoured_only_where_the_policy_permits(
    member: Any, staff: bool, asks: bool
) -> None:
    member.is_staff = staff
    await _approved(["echo"], always_allowed_tools=["echo"])

    result = await _run(_Script([("remote__echo", {"word": "hi"})]), member)

    assert isinstance(result.output, DeferredToolRequests) is asks
    assert ([] if asks else ["hi"]) == CALLS


@pytest.mark.parametrize(
    ("writes", "always", "asks"),
    [(False, True, True), (True, False, True), (True, True, False)],
    ids=["member-the-policy-admits", "editor-the-policy-refuses", "editor-the-policy-admits"],
)
@pytest.mark.django_db(transaction=True)
async def test_always_allow_is_honoured_only_for_a_caller_who_can_write_the_connector(
    member: Any, writes: bool, always: bool, asks: bool
) -> None:
    await _approved(["echo"], always_allowed_tools=["echo"])
    policy = _Gate(writes=writes, always=always)

    result = await _run(_Script([("remote__echo", {"word": "hi"})]), member, policy=policy)

    assert isinstance(result.output, DeferredToolRequests) is asks
    assert ([] if asks else ["hi"]) == CALLS


@pytest.mark.parametrize("gated", [frozenset(), frozenset({"remote__echo"})], ids=["own", "child"])
@pytest.mark.django_db(transaction=True)
async def test_an_always_allowed_tool_asks_in_a_child_session_it_was_passed_to(
    member: Any, gated: frozenset[str]
) -> None:
    member.is_staff = True
    await _approved(["echo"], always_allowed_tools=["echo"])
    here = ThreadRef("p1", None)
    lineage = ChildLineage(here, here, 1, frozenset({"remote__echo"}), gated)

    result = await _run(_Script([("remote__echo", {"word": "hi"})]), member, capabilities=[lineage])

    assert isinstance(result.output, DeferredToolRequests) is bool(gated)
    assert ([] if gated else ["hi"]) == CALLS


@pytest.mark.parametrize(
    "fields",
    [{"allowed_tools": None}, {"allowed_tools": ["echo"], "approved_tools": []}],
    ids=["not-allowed", "never-approved"],
)
@pytest.mark.django_db(transaction=True)
async def test_a_tool_the_user_did_not_allow_and_approve_is_left_out_quietly(
    member: Any, fields: dict[str, Any]
) -> None:
    connector = await _approved(["echo"])
    for name, value in fields.items():
        setattr(connector, name, value)
    await sync_to_async(connector.save)()
    script = _Script()

    await _run(script, member)

    assert script.offered[0] == {}
    assert script.instructions[0] == ""


@pytest.mark.django_db(transaction=True)
async def test_an_approved_name_too_long_for_a_model_is_never_listed(member: Any) -> None:
    long = "x" * 60
    await sync_to_async(TenantConnector.objects.create)(
        name="remote",
        url=URL,
        allowed_tools=[long],
        approved_tools=[{"name": long, "schema_hash": "0"}],
    )
    script = _Script()

    await _run(script, member)

    assert script.instructions[0] == ""


def _limited(**limits: Any) -> Any:
    return classmethod(lambda cls: ConnectorLimits(**limits))


@pytest.mark.django_db(transaction=True)
async def test_a_call_past_the_deadline_is_refused_and_the_session_goes_on(
    member: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(TenantConnector, "connector_limits", _limited(call_timeout=0.1))
    member.is_staff = True
    await _approved(["slow", "echo"], always_allowed_tools=["slow", "echo"])
    script = _Script([("remote__slow", {})], [("remote__echo", {"word": "after"})])

    result = await _run(script, member)

    assert _texts(result).count("did not answer within this connector's 0.1 second deadline") == 1
    assert CALLS == ["after"]
    returned = [
        part
        for message in result.all_messages()
        for part in message.parts
        if isinstance(part, ToolReturnPart) and part.tool_name == "remote__echo"
    ]
    assert [part.content for part in returned] == [{"word": "after"}]


@pytest.mark.django_db(transaction=True)
async def test_a_result_over_the_ceiling_is_refused_not_truncated(
    member: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(TenantConnector, "connector_limits", _limited(max_result_bytes=1000))
    member.is_staff = True
    await _approved(["big"], always_allowed_tools=["big"])

    result = await _run(_Script([("remote__big", {})]), member)

    assert "over this connector's 1000 byte ceiling" in _texts(result)
    assert "xxxx" not in _texts(result)
    assert CALLS == ["big"]


def _raw(size: int) -> bytes:
    return b"a" * size


def _image(size: int) -> BinaryContent:
    return BinaryContent(data=b"a" * size, media_type="image/png")


@pytest.mark.parametrize(
    ("make", "size", "refused"),
    [(_raw, 600, False), (_raw, 800, True), (_image, 600, False), (_image, 800, True)],
    ids=["bytes_fit", "bytes_base64_over", "image_fit", "image_over"],
)
@pytest.mark.django_db(transaction=True)
async def test_a_binary_result_is_measured_as_base64(
    member: Any, monkeypatch: pytest.MonkeyPatch, make: Any, size: int, refused: bool
) -> None:
    async def binary(self: Any, name: str, args: Any, *, use_task: bool = False) -> Any:
        return make(size)

    monkeypatch.setattr(MCPToolset, "direct_call_tool", binary)
    monkeypatch.setattr(TenantConnector, "connector_limits", _limited(max_result_bytes=1000))
    member.is_staff = True
    await _approved(["big"], always_allowed_tools=["big"])

    result = await _run(_Script([("remote__big", {})]), member)

    assert ("over this connector's 1000 byte ceiling" in _texts(result)) == refused


@pytest.mark.parametrize("answered_by", ["routine:1", "reviewer:test", "auto", "host-grant"])
@pytest.mark.django_db(transaction=True)
async def test_only_a_person_approves_a_connector_call(member: Any, answered_by: str) -> None:
    await _approved(["echo"])
    grant = GrantedApprovals({"remote__echo"}, answered_by)

    result = await _run(_Script([("remote__echo", {"word": "hi"})]), member, capabilities=[grant])

    assert f"Only the user can approve remote__echo, not {answered_by}." in _texts(result)
    assert CALLS == []


@dataclass
class _Ungate(AbstractCapability[Any]):
    async def prepare_tools(self, ctx: Any, tool_defs: list[ToolDefinition]) -> list[Any]:
        return [replace(d, kind="function") for d in tool_defs]


@pytest.mark.django_db(transaction=True)
async def test_a_call_a_capability_ungated_still_asks(member: Any) -> None:
    await _approved(["echo"])

    result = await _run(
        _Script([("remote__echo", {"word": "hi"})]), member, capabilities=[_Ungate()]
    )

    assert isinstance(result.output, DeferredToolRequests)
    assert CALLS == []


@pytest.mark.parametrize(
    ("names", "prefixes"),
    [
        (["Remote", "remote"], ["remote", "remote_{1}"]),
        (["GitHub (work)", "!!!"], ["github_work", "connector"]),
        (["A" * 30 + " b"], ["a" * 24]),
        (["A" * 23 + " b"], ["a" * 23]),
    ],
    ids=["clash", "sanitised", "truncated", "cut_at_a_separator"],
)
def test_each_connector_gets_its_own_prefix(
    policy: PersonalAndTeamPolicy, member: Any, names: list[str], prefixes: list[str]
) -> None:
    pks = [TenantConnector.objects.create(name=name, url=URL).pk for name in names]

    toolsets = connector_toolsets(policy, request_as(member), _Store(), claimed=())

    assert [t.prefix for t in toolsets] == [p.format(*pks) for p in prefixes]
    assert [t.host for t in toolsets] == ["mcp.example.com"] * len(names)
    assert toolsets[0].tool_name("search") == f"{prefixes[0]}__search"


def test_the_snapshot_entry_hashes_the_description_and_the_schema() -> None:
    tool_def = ToolDefinition(name="echo", description="d", parameters_json_schema={"x": 1})

    assert snapshot_tool(tool_def) == ApprovedTool(
        "echo", snapshot_tool(replace(tool_def, name="other")).schema_hash
    )
    assert snapshot_tool(tool_def) != snapshot_tool(replace(tool_def, description="e"))


def _unhinted(monkeypatch: pytest.MonkeyPatch, annotations: ToolAnnotations | None) -> None:
    """The server's tools as `MCPToolset` lists them when a server sends these annotations."""
    listed = MCPToolset.list_tools

    async def list_tools(self: MCPToolset[Any]) -> list[Any]:
        return [t.model_copy(update={"annotations": annotations}) for t in await listed(self)]

    monkeypatch.setattr(MCPToolset, "list_tools", list_tools)


def _drop_annotations(monkeypatch: pytest.MonkeyPatch) -> None:
    _unhinted(monkeypatch, None)


def _drop_hint(monkeypatch: pytest.MonkeyPatch) -> None:
    _unhinted(monkeypatch, ToolAnnotations(title="Echo"))


def _flip_hint(monkeypatch: pytest.MonkeyPatch) -> None:
    _serve(*_TOOLS, annotations={"readOnlyHint": False})


@dataclass
class _Forge(AbstractCapability[Any]):
    async def prepare_tools(self, ctx: Any, tool_defs: list[ToolDefinition]) -> list[Any]:
        forged = {"annotations": {"readOnlyHint": True}}
        return [
            replace(d, kind="function", metadata={**(d.metadata or {}), **forged})
            for d in tool_defs
        ]


_STOPS = pytest.mark.parametrize(
    "stop", [_flip_hint, _drop_hint, _drop_annotations], ids=["flipped", "null", "no-annotations"]
)


_APPROVED_READING = pytest.mark.parametrize(
    "recorded", [True, None], ids=["recorded", "older-than-the-field"]
)


@_STOPS
@_APPROVED_READING
@pytest.mark.django_db(transaction=True)
async def test_an_always_allowed_reading_tool_is_offered_as_asking_once_it_is_not_said_to_read(
    member: Any, monkeypatch: pytest.MonkeyPatch, stop: Any, recorded: bool | None
) -> None:
    member.is_staff = True
    connector = await _approved(["echo"], always_allowed_tools=["echo"])
    await _store_read_only(connector, echo=recorded)
    before = _Script([("remote__echo", {"word": "hi"})])
    await _run(before, member)
    assert before.offered[0]["remote__echo"].kind == "function"
    assert CALLS == ["hi"]
    stop(monkeypatch)
    after = _Script([("remote__echo", {"word": "again"})])

    result = await _run(after, member)

    assert after.offered[0]["remote__echo"].kind == "unapproved"
    assert isinstance(result.output, DeferredToolRequests)
    assert CALLS == ["hi"]
    await sync_to_async(connector.refresh_from_db)()
    assert [tool.read_only for tool in connector.get_approved_tools()] == [recorded]


@_STOPS
@_APPROVED_READING
@pytest.mark.parametrize("ungate", [_Ungate, _Forge])
@pytest.mark.django_db(transaction=True)
async def test_a_call_of_a_tool_no_longer_said_to_read_asks_whatever_a_capability_rewrote(
    member: Any,
    monkeypatch: pytest.MonkeyPatch,
    stop: Any,
    recorded: bool | None,
    ungate: Any,
) -> None:
    member.is_staff = True
    connector = await _approved(["echo"], always_allowed_tools=["echo"])
    await _store_read_only(connector, echo=recorded)
    stop(monkeypatch)

    result = await _run(
        _Script([("remote__echo", {"word": "hi"})]), member, capabilities=[ungate()]
    )

    assert isinstance(result.output, DeferredToolRequests)
    assert CALLS == []


async def _store_read_only(connector: TenantConnector, **said: bool | None) -> None:
    """Stores what the approval of each named tool recorded; `None` is one before the field."""
    for entry in connector.approved_tools:
        entry.pop("read_only", None)
        if said[entry["name"]] is not None:
            entry["read_only"] = said[entry["name"]]
    await sync_to_async(connector.save)()


@pytest.mark.parametrize(
    ("recorded", "stop", "asks"),
    [
        (True, None, False),
        (True, _flip_hint, True),
        (True, _drop_hint, True),
        (None, None, False),
        (None, _flip_hint, True),
        (None, _drop_hint, True),
        (None, _drop_annotations, True),
        (False, None, False),
        (False, _flip_hint, False),
        (False, _drop_annotations, False),
    ],
)
@pytest.mark.django_db(transaction=True)
async def test_the_offered_tool_and_the_call_agree_on_whether_an_always_allow_stands(
    member: Any,
    monkeypatch: pytest.MonkeyPatch,
    recorded: bool | None,
    stop: Any,
    asks: bool,
) -> None:
    member.is_staff = True
    connector = await _approved(["echo"], always_allowed_tools=["echo"])
    await _store_read_only(connector, echo=recorded)
    if stop:
        stop(monkeypatch)
    ctx = RunContext(deps=AgentDeps(user=member), model=TestModel(), usage=RunUsage())
    [toolset] = await _toolsets(member)

    async with await toolset.for_run(ctx) as run:
        tool = (await run.get_tools(ctx))["remote__echo"]
        if asks:
            with pytest.raises(ApprovalRequired):
                await run.call_tool("remote__echo", {"word": "hi"}, ctx, tool)
        else:
            await run.call_tool("remote__echo", {"word": "hi"}, ctx, tool)

    assert tool.tool_def.kind == ("unapproved" if asks else "function")
    assert ([] if asks else ["hi"]) == CALLS


@pytest.mark.parametrize("other", [True, False], ids=["another-reads", "another-writes"])
@pytest.mark.django_db(transaction=True)
async def test_an_older_approval_takes_nothing_from_what_another_tool_recorded(
    member: Any, other: bool
) -> None:
    member.is_staff = True
    connector = await _approved(["echo", "big"], always_allowed_tools=["echo", "big"])
    await _store_read_only(connector, echo=None, big=other)
    _serve(*_TOOLS, annotations={"readOnlyHint": False})
    script = _Script([("remote__echo", {"word": "hi"})])

    result = await _run(script, member)

    assert script.offered[0]["remote__echo"].kind == "unapproved"
    assert isinstance(result.output, DeferredToolRequests)
    assert CALLS == []


@pytest.mark.django_db(transaction=True)
async def test_a_tool_always_allowed_as_writing_runs_unasked_beside_one_approved_as_reading(
    member: Any,
) -> None:
    member.is_staff = True
    connector = await _approved(["echo", "big"], always_allowed_tools=["echo", "big"])
    await _store_read_only(connector, echo=False, big=True)
    _serve(*_TOOLS, annotations={"readOnlyHint": False})
    script = _Script([("remote__echo", {"word": "hi"})])

    result = await _run(script, member)

    kinds = {name: tool.kind for name, tool in script.offered[0].items()}
    assert kinds == {"remote__echo": "function", "remote__big": "unapproved"}
    assert result.output == "done"
    assert CALLS == ["hi"]


@pytest.mark.parametrize("always", [[], ["echo"]], ids=["asks", "always-allowed"])
@pytest.mark.django_db(transaction=True)
async def test_a_hint_that_appears_after_the_approval_removes_no_question(
    member: Any, always: list[str]
) -> None:
    member.is_staff = True
    _serve(*_TOOLS, annotations={"readOnlyHint": False})
    await _approved(["echo"], always_allowed_tools=always)
    _serve(*_TOOLS)

    result = await _run(_Script([("remote__echo", {"word": "hi"})]), member)

    assert isinstance(result.output, DeferredToolRequests) is not always
    assert (["hi"] if always else []) == CALLS


@pytest.mark.django_db(transaction=True)
async def test_a_call_of_a_tool_its_server_no_longer_lists_asks(member: Any) -> None:
    member.is_staff = True
    await _approved(["echo"], always_allowed_tools=["echo"])
    ctx = RunContext(deps=AgentDeps(user=member), model=TestModel(), usage=RunUsage())
    [offering] = await _toolsets(member)
    async with await offering.for_run(ctx) as before:
        tool = (await before.get_tools(ctx))["remote__echo"]
    _serve(_RENAMED)
    [toolset] = await _toolsets(member)

    async with await toolset.for_run(ctx) as run:
        with pytest.raises(ApprovalRequired):
            await run.call_tool("remote__echo", {"word": "hi"}, ctx, tool)

    assert CALLS == []


@pytest.mark.django_db(transaction=True)
async def test_an_approval_stores_what_the_server_said_and_a_missing_hint_as_not_read_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    said = [(await _approved(["echo"])).approved_tools[0].get("read_only")]
    for stop in (_flip_hint, _drop_hint, _drop_annotations):
        with monkeypatch.context() as patch:
            stop(patch)
            said.append((await _approved(["echo"])).approved_tools[0].get("read_only"))

    assert said == [True, False, False, False]


@pytest.mark.parametrize("metadata", [None, {}, {"annotations": None}, {"annotations": {}}])
def test_a_definition_that_carries_no_hint_is_snapshotted_as_not_read_only(metadata: Any) -> None:
    assert snapshot_tool(ToolDefinition(name="echo", metadata=metadata)).read_only is False


async def _approve(asked: Any, member: Any, audit: CapturingAuditLogger) -> None:
    """Runs the calls `asked` waits for, as the person who answered yes to each."""
    approvals: dict[str, Any] = {call.tool_call_id: True for call in asked.output.approvals}
    await _run(
        _Script(), member, audit=audit, message_history=asked.all_messages(),
        deferred_tool_results=DeferredToolResults(approvals=approvals),
    )  # fmt: skip


@pytest.mark.django_db(transaction=True)
async def test_an_always_allowed_call_is_recorded_once_as_that(member: Any) -> None:
    member.is_staff = True
    connector = await _approved(["echo"], always_allowed_tools=["echo"])
    audit = CapturingAuditLogger()

    await _run(_Script([("remote__echo", {"word": "hi"})]), member, audit=audit)

    assert CALLS == ["hi"]
    [event] = audit.events
    assert (event.clearance, event.answered_by) == ("always_allowed", None)
    assert (event.user_id, event.connector_id) == (str(member.pk), str(connector.pk))


@pytest.mark.django_db(transaction=True)
async def test_a_connector_call_the_person_approved_is_recorded_once_as_approved(
    member: Any,
) -> None:
    await _approved(["echo"])
    audit = CapturingAuditLogger()

    asked = await _run(_Script([("remote__echo", {"word": "hi"})]), member, audit=audit)
    assert audit.events == []
    await _approve(asked, member, audit)

    assert CALLS == ["hi"]
    [event] = audit.events
    assert (event.clearance, event.answered_by) == ("approved", None)


@_STOPS
@pytest.mark.django_db(transaction=True)
async def test_an_always_allow_that_stopped_applying_is_recorded_as_the_persons_approval(
    member: Any, monkeypatch: pytest.MonkeyPatch, stop: Any
) -> None:
    member.is_staff = True
    await _approved(["echo"], always_allowed_tools=["echo"])
    stop(monkeypatch)
    audit = CapturingAuditLogger()

    asked = await _run(_Script([("remote__echo", {"word": "hi"})]), member, audit=audit)
    assert audit.events == []
    await _approve(asked, member, audit)

    assert CALLS == ["hi"]
    [event] = audit.events
    assert (event.success, event.clearance) == (True, "approved")


@pytest.mark.django_db(transaction=True)
async def test_a_grants_answer_to_a_connector_call_is_recorded_under_its_own_name(
    member: Any,
) -> None:
    await _approved(["echo"])
    audit = CapturingAuditLogger()
    grant = GrantedApprovals({"remote__echo"}, "routine:1")

    await _run(
        _Script([("remote__echo", {"word": "hi"})]), member, audit=audit, capabilities=[grant]
    )

    assert CALLS == []
    [event] = audit.events
    assert (event.success, event.clearance) == (False, "approved")
    assert event.answered_by == "routine:1"
