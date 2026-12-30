from __future__ import annotations

import importlib
import json
import logging
import time
from collections.abc import Sequence
from typing import Any

import pytest
from asgiref.sync import sync_to_async
from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from django.urls import clear_url_caches, path
from django.utils.functional import SimpleLazyObject
from django_service_specs import Parameter, Parameters, ServiceSpec, Unrestricted
from django_spec_mcp import MCPServer
from django_spec_mcp.auth.backends.allow_any_backend import AllowAnyBackend
from django_spec_mcp.registry.types.ui_tool_meta import UIToolMeta
from django_spec_mcp.types.ui_visibility import UIVisibility
from mcp.types import Tool
from pydantic_ai import mcp as pydantic_ai_mcp
from pydantic_ai.mcp import MCPToolset
from pydantic_ai.tools import ToolDefinition

from django_spec_agents.connectors import (
    ApprovedTool,
    ConnectorLimits,
    ConnectorViewRefusedError,
    connector_view_toolset,
    list_connector_tools,
    snapshot_tool,
)
from tests.connectors.raise_quoting_a_key import DESCRIBED, KEY, raise_quoting_a_key
from tests.connectors.test_connector_toolset import _client, _listed, _run, _Script, _Store
from tests.connectors.testapp.models import FakeDnsPolicy, TenantConnector
from tests.policy.audit.capturing_audit_logger import CapturingAuditLogger

URL = "https://mcp.example.com/mcp/"
VIEW = "ui://remote/board"
APP = (UIVisibility.APP,)
MODEL = (UIVisibility.MODEL,)
WORD = Parameters.of(Parameter("word", "string", required=True))
server_module = importlib.import_module("django_spec_agents.connectors.utils")
urlpatterns: list[Any] = []


def _echo(*, word: str) -> dict[str, Any]:
    return {"word": word}


def _dump() -> dict[str, Any]:
    return {"blob": "x" * 4096}


def _slow() -> dict[str, Any]:
    time.sleep(0.5)
    return {}


_TOOLS: list[tuple[str, Any, Parameters, Sequence[UIVisibility]]] = [
    ("board", _echo, WORD, ()),
    ("save", _echo, WORD, APP),
    ("peek", _echo, WORD, MODEL),
    ("dump", _dump, Parameters.of(), APP),
    ("slow", _slow, Parameters.of(), APP),
]


def _serve(description: str = "Saves.") -> None:
    server = MCPServer(name="remote", auth_backend=AllowAnyBackend())
    server.register_ui_resource(name="board", uri=VIEW, html="<!doctype html>")
    for name, service, reads, visibility in _TOOLS:
        spec = ServiceSpec(service=service, reads=reads, permissions=[Unrestricted()], atomic=False)
        server.register_tool(
            spec,
            name=name,
            description=description if name == "save" else f"{name}.",
            annotations={"readOnlyHint": True},
            ui=UIToolMeta(resource_uri=VIEW, visibility=visibility),
        )
    urlpatterns[:] = [path("mcp/", server.async_urls)]
    clear_url_caches()


@pytest.fixture(autouse=True)
def wire(settings: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    settings.ROOT_URLCONF = __name__
    _serve()
    monkeypatch.setattr(server_module, "connector_http_client", _client)


async def _split() -> tuple[dict[str, Any], dict[str, Any]]:
    model, app_only = await list_connector_tools(
        MCPToolset(URL, http_client=_client(FakeDnsPolicy()))
    )
    return {t.name: t for t in model}, {t.name: t for t in app_only}


async def _connector(allowed: Sequence[str], approved: Sequence[str] | None = None) -> Any:
    model, app_only = await _split()
    listed = model | app_only
    connector = TenantConnector(name="remote", url=URL, allowed_tools=list(allowed))
    connector.set_approved_tools(snapshot_tool(listed[n]) for n in (approved or allowed))
    await sync_to_async(connector.save)()
    return connector


def _limit(monkeypatch: pytest.MonkeyPatch, **limits: Any) -> None:
    limited = classmethod(lambda cls: ConnectorLimits(**limits))
    monkeypatch.setattr(TenantConnector, "connector_limits", limited)


async def _view_call(
    connector: Any, name: str, arguments: Any = None, **options: Any
) -> tuple[dict[str, Any], CapturingAuditLogger]:
    audit = CapturingAuditLogger()
    toolset = await connector_view_toolset(connector, _Store(), None)
    async with toolset:
        result = await toolset.call_tool_for_view(
            name, {"word": "hi"} if arguments is None else arguments, audit_logger=audit, **options
        )
    return result, audit


async def _refused(
    connector: Any, name: str, match: str, arguments: Any = None, **options: Any
) -> CapturingAuditLogger:
    audit = CapturingAuditLogger()
    toolset = await connector_view_toolset(connector, _Store(), None)
    with pytest.raises(ConnectorViewRefusedError, match=match):
        async with toolset:
            await toolset.call_tool_for_view(
                name,
                {"word": "hi"} if arguments is None else arguments,
                audit_logger=audit,
                **options,
            )
    return audit


async def test_the_listing_splits_model_tools_from_app_only_tools() -> None:
    model, app_only = await _split()

    assert sorted(model) == ["board", "peek"]
    assert sorted(app_only) == ["dump", "save", "slow"]


async def test_a_listed_model_tool_snapshots_as_the_run_lists_it() -> None:
    model, _ = await _split()
    run = await _listed()

    assert sorted(run) == ["board", "peek"]
    assert {n: snapshot_tool(t) for n, t in model.items()} == {
        n: snapshot_tool(t) for n, t in run.items()
    }


async def test_the_snapshot_marks_an_app_only_tool_and_no_other() -> None:
    model, app_only = await _split()

    assert snapshot_tool(app_only["save"]).app_only is True
    assert snapshot_tool(model["board"]).app_only is False
    assert snapshot_tool(model["peek"]).app_only is False


async def test_an_app_only_mark_is_part_of_the_match() -> None:
    _, app_only = await _split()
    entry = snapshot_tool(app_only["save"])

    assert entry != ApprovedTool(entry.name, entry.schema_hash, entry.view_uri)


def test_a_snapshot_stored_by_0_35_0_loads_unchanged() -> None:
    stored = json.loads(
        '[{"name": "board", "schema_hash": "abc"},'
        ' {"name": "pin", "schema_hash": "def", "view_uri": "ui://remote/board"}]'
    )
    connector = TenantConnector(name="remote", url=URL, approved_tools=stored)

    loaded = connector.get_approved_tools()

    assert loaded == (
        ApprovedTool("board", "abc"),
        ApprovedTool("pin", "def", "ui://remote/board"),
    )
    assert [entry.app_only for entry in loaded] == [False, False]
    connector.set_approved_tools(loaded)
    assert connector.approved_tools == stored


def test_an_app_only_entry_is_stored_and_read_back_marked() -> None:
    connector = TenantConnector(name="remote", url=URL)

    connector.set_approved_tools([ApprovedTool("save", "abc", VIEW, app_only=True)])

    assert connector.approved_tools == [
        {"name": "save", "schema_hash": "abc", "view_uri": VIEW, "app_only": True}
    ]
    assert connector.get_approved_tools() == (ApprovedTool("save", "abc", VIEW, app_only=True),)


@pytest.mark.django_db(transaction=True)
async def test_an_approved_app_only_tool_is_called_for_a_view_and_audited() -> None:
    connector = await _connector(["save"])

    result, audit = await _view_call(
        connector, "save", organization_id="org-1", ip_address="10.0.0.9"
    )

    assert result["isError"] is False
    assert result["structuredContent"] == {"word": "hi"}
    [event] = audit.events
    assert event.success is True
    assert event.tool_name == "remote__save"
    assert event.connector_id == str(connector.pk)
    assert event.connector_host == "mcp.example.com"
    assert event.started_by == "view"
    assert event.arguments_repr == json.dumps({"word": "hi"})
    assert event.result_size == len(str(result))
    assert (event.organization_id, event.ip_address) == ("org-1", "10.0.0.9")
    assert (event.clearance, event.answered_by, event.user_id) == ("approved", None, None)


@pytest.mark.django_db(transaction=True)
async def test_a_tool_visible_to_both_is_called_for_a_view() -> None:
    connector = await _connector(["board"])

    result, _ = await _view_call(connector, "board")

    assert result["structuredContent"] == {"word": "hi"}


@pytest.mark.django_db(transaction=True)
async def test_a_view_call_is_audited_when_json_cannot_write_its_arguments() -> None:
    connector = await _connector([], approved=["save"])

    audit = await _refused(
        connector, "save", "not one this connector allows", {"word": "hi", 1: "at"}
    )

    [event] = audit.events
    assert json.loads(event.arguments_repr) == {"1": "at", "word": "hi"}


@pytest.mark.django_db(transaction=True)
async def test_a_tool_not_allowed_is_refused_and_audited() -> None:
    connector = await _connector([], approved=["save"])

    audit = await _refused(
        connector, "save", "not one this connector allows", {"word": "hi", "at": 1}
    )

    [event] = audit.events
    assert event.success is False
    assert event.started_by == "view"
    assert event.arguments_repr == json.dumps({"at": 1, "word": "hi"})
    assert "not one this connector allows" in (event.error or "")


@pytest.mark.django_db(transaction=True)
async def test_a_tool_not_in_the_snapshot_is_refused() -> None:
    connector = await _connector(["save", "board"], approved=["board"])

    await _refused(connector, "save", "the user has not approved")


@pytest.mark.django_db(transaction=True)
async def test_a_tool_whose_schema_changed_since_approval_is_refused() -> None:
    connector = await _connector(["save"])
    _serve(description="Saves, and now deletes.")

    await _refused(connector, "save", "changed on its server since the user approved it")


@pytest.mark.django_db(transaction=True)
async def test_a_tool_the_server_no_longer_lists_is_refused() -> None:
    connector = await _connector(["save"])
    connector.set_approved_tools([ApprovedTool("gone", "abc", app_only=True)])
    connector.allowed_tools = ["gone"]

    await _refused(connector, "gone", "changed on its server since the user approved it")


@pytest.mark.django_db(transaction=True)
async def test_a_tool_not_visible_to_apps_is_refused() -> None:
    connector = await _connector(["peek"])

    await _refused(connector, "peek", "not visible to apps")


@pytest.mark.django_db(transaction=True)
async def test_a_result_over_max_result_bytes_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    _limit(monkeypatch, max_result_bytes=1024)
    connector = await _connector(["dump"])

    audit = await _refused(connector, "dump", "over this connector's 1024 byte ceiling", {})

    [event] = audit.events
    assert event.success is False


@pytest.mark.django_db(transaction=True)
async def test_a_call_past_the_deadline_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    _limit(monkeypatch, call_timeout=0.1)
    connector = await _connector(["slow"])

    await _refused(
        connector, "slow", "did not answer within this connector's 0.1 second deadline", {}
    )


@pytest.mark.django_db(transaction=True)
async def test_a_call_answered_by_anyone_but_the_user_is_refused() -> None:
    connector = await _connector(["save"])

    audit = await _refused(connector, "save", "Only the user can approve", answered_by="routine:7")

    [event] = audit.events
    assert (event.success, event.answered_by) == (False, "routine:7")
    assert event.clearance == "approved"


def _no_session() -> Any:
    raise RuntimeError("no session")


@pytest.mark.parametrize(
    ("user", "user_id"),
    [
        (get_user_model()(pk=7), "7"),
        (AnonymousUser(), None),
        (SimpleLazyObject(_no_session), "<unprintable>"),
    ],
    ids=["a-user", "anonymous", "a-lazy-user-that-raises"],
)
@pytest.mark.django_db(transaction=True)
async def test_a_view_call_names_the_user_the_route_passed(user: Any, user_id: str | None) -> None:
    result, audit = await _view_call(await _connector(["save"]), "save", user=user)

    assert result["isError"] is False
    assert [event.user_id for event in audit.events] == [user_id]


@pytest.mark.django_db(transaction=True)
async def test_a_refused_view_call_names_the_user_too() -> None:
    connector = await _connector([], approved=["save"])

    audit = await _refused(
        connector, "save", "not one this connector allows", user=get_user_model()(pk=7)
    )

    assert [event.user_id for event in audit.events] == ["7"]


@pytest.mark.django_db(transaction=True)
async def test_a_tool_neither_allowed_nor_approved_is_refused_as_not_allowed() -> None:
    connector = await _connector([], approved=[])

    await _refused(connector, "save", "not one this connector allows")


@pytest.mark.django_db(transaction=True)
async def test_an_answered_by_mark_on_a_tool_not_allowed_is_refused_as_not_allowed() -> None:
    connector = await _connector([], approved=["save"])

    await _refused(connector, "save", "not one this connector allows", answered_by="routine:7")


class _RaisingAuditLogger:
    def record(self, event: Any) -> None:
        raise RuntimeError("audit db down")


@pytest.mark.django_db(transaction=True)
async def test_a_raising_audit_logger_still_returns_the_result(
    caplog: pytest.LogCaptureFixture,
) -> None:
    connector = await _connector(["save"])
    toolset = await connector_view_toolset(connector, _Store(), None)

    async with toolset:
        result = await toolset.call_tool_for_view(
            "save", {"word": "hi"}, audit_logger=_RaisingAuditLogger()
        )

    assert result["structuredContent"] == {"word": "hi"}
    assert "event dropped" in caplog.text


@pytest.mark.django_db(transaction=True)
async def test_a_raising_audit_logger_keeps_the_refusal() -> None:
    connector = await _connector([], approved=["save"])
    toolset = await connector_view_toolset(connector, _Store(), None)

    with pytest.raises(ConnectorViewRefusedError, match="not one this connector allows"):
        async with toolset:
            await toolset.call_tool_for_view(
                "save", {"word": "hi"}, audit_logger=_RaisingAuditLogger()
            )


@pytest.mark.django_db(transaction=True)
async def test_an_is_error_result_is_returned_and_audited_as_a_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def errored(self: Any, name: str, arguments: Any = None) -> dict[str, Any]:
        return {"content": [{"type": "text", "text": "no such room"}], "isError": True}

    monkeypatch.setattr(MCPToolset, "call_tool_for_app", errored)
    connector = await _connector(["save"])

    result, audit = await _view_call(connector, "save")

    [event] = audit.events
    assert (result["isError"], event.success) == (True, False)


@pytest.mark.django_db(transaction=True)
async def test_an_error_from_the_server_is_audited_as_a_failure() -> None:
    connector = await _connector(["save"])
    audit = CapturingAuditLogger()
    toolset = await connector_view_toolset(connector, _Store(), None)

    with pytest.raises(pydantic_ai_mcp.MCPError):
        async with toolset:
            await toolset.call_tool_for_view("save", ["not", "an", "object"], audit_logger=audit)

    [event] = audit.events
    assert event.success is False
    assert event.started_by == "view"


@pytest.mark.django_db(transaction=True)
async def test_an_approved_app_only_tool_never_reaches_a_model_run(
    member: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    member.is_staff = True
    await _connector(["save", "board"])
    monkeypatch.setattr(pydantic_ai_mcp, "_is_visible_to", lambda tool, audience: True)
    script = _Script()

    await _run(script, member)

    assert sorted(script.offered[0]) == ["remote__board"]
    assert "save" not in script.instructions[0]


@pytest.mark.django_db(transaction=True)
async def test_a_run_never_names_an_approved_app_only_tool_as_unavailable(member: Any) -> None:
    member.is_staff = True
    await _connector(["save", "board"])
    script = _Script()

    await _run(script, member)

    assert sorted(script.offered[0]) == ["remote__board"]
    assert "save" not in script.instructions[0]


async def test_a_tool_visible_to_no_one_is_in_neither_list() -> None:
    hidden = Tool.model_validate(
        {"name": "hidden", "inputSchema": {"type": "object"}, "_meta": {"ui": {"visibility": []}}}
    )

    class _Listing:
        async def list_tools(self) -> list[Tool]:
            return [hidden]

    assert await list_connector_tools(_Listing()) == ((), ())


def test_a_tool_visible_to_no_one_is_not_snapshotted_as_app_only() -> None:
    hidden = ToolDefinition(name="hidden", metadata={"meta": {"ui": {"visibility": []}}})

    assert snapshot_tool(hidden).app_only is False


class _QuotingAuditLogger:
    def record(self, event: Any) -> None:
        raise_quoting_a_key()


@pytest.mark.django_db(transaction=True)
async def test_a_views_failed_call_is_audited_without_what_the_error_says(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connector = await _connector(["save"])
    toolset = await connector_view_toolset(connector, _Store(), None)
    audit = CapturingAuditLogger()

    async def fail(self: Any, name: str, arguments: Any) -> Any:
        raise_quoting_a_key()

    monkeypatch.setattr(MCPToolset, "call_tool_for_app", fail)

    with pytest.raises(RuntimeError, match=KEY):
        async with toolset:
            await toolset.call_tool_for_view("save", {"word": "hi"}, audit_logger=audit)

    [event] = audit.events
    assert (event.success, event.error) == (False, DESCRIBED)
    assert KEY not in repr(event)


@pytest.mark.django_db(transaction=True)
async def test_a_views_refused_call_is_audited_in_the_librarys_own_words() -> None:
    connector = await _connector([], approved=["save"])

    audit = await _refused(connector, "save", "not one this connector allows")

    [event] = audit.events
    assert event.error == "ConnectorViewRefusedError: 'save' is not one this connector allows."


@pytest.mark.django_db(transaction=True)
async def test_a_raising_audit_logger_is_logged_without_what_its_error_says(
    caplog: pytest.LogCaptureFixture,
) -> None:
    connector = await _connector(["save"])
    toolset = await connector_view_toolset(connector, _Store(), None)

    async with toolset:
        result = await toolset.call_tool_for_view(
            "save", {"word": "hi"}, audit_logger=_QuotingAuditLogger()
        )

    assert result["structuredContent"] == {"word": "hi"}
    [record] = [r for r in caplog.records if "event dropped" in r.getMessage()]
    assert KEY not in logging.Formatter().format(record)
    assert (record.exc_info, record.exc_text, record.stack_info) == (None, None, None)
    assert record.levelno == logging.ERROR
    assert record.getMessage() == (
        "audit logger '_QuotingAuditLogger' raised while recording 'remote__save'; "
        f"event dropped: {DESCRIBED}"
    )
