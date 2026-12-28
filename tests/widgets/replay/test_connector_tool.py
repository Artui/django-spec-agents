from __future__ import annotations

import importlib
from collections.abc import Callable
from dataclasses import replace
from typing import Any

import pytest
from asgiref.sync import sync_to_async
from django.contrib.auth import get_user_model
from django.http import HttpRequest
from django.urls import clear_url_caches, path
from django_service_specs import Parameter, Parameters, ServiceSpec
from django_spec_mcp import MCPServer
from django_spec_mcp.auth.backends.allow_any_backend import AllowAnyBackend
from pydantic_ai.capabilities import PrepareTools
from pydantic_ai.mcp import MCPToolset
from pydantic_ai.toolsets import CombinedToolset, WrapperToolset

from django_spec_agents import AgentDeps, ToolGuard, ToolGuardConfig, ToolRegistry
from django_spec_agents.connectors import connector_toolsets, list_connector_tools, snapshot_tool
from django_spec_agents.widgets.replay_tool_call import replay_tool_call
from django_spec_agents.widgets.types.replay_call import ReplayCall
from django_spec_agents.widgets.types.replay_mode import ReplayMode
from django_spec_agents.widgets.types.replay_result import ReplayResult
from django_spec_agents.widgets.types.replay_status import ReplayStatus
from tests.connectors.conftest import PUBLIC, request_as
from tests.connectors.test_connector_toolset import _client
from tests.connectors.testapp.models import (
    DNS,
    FakeDnsPolicy,
    PersonalAndTeamPolicy,
    TenantConnector,
)
from tests.policy.audit.capturing_audit_logger import CapturingAuditLogger
from tests.spec_tools.kernel_specs import DenyAll, allow

URL = "https://mcp.example.com/mcp/"
CALLS: list[str] = []
_WORD = Parameters.of(Parameter("word", "string", required=True))
_utils = importlib.import_module("django_spec_agents.connectors.utils")
urlpatterns: list[Any] = []


class _ByToken(AllowAnyBackend):
    """Seats the user whose name the bearer token carries."""

    def authenticate(self, request: HttpRequest) -> Any:
        token = super().authenticate(request)
        username = request.headers.get("Authorization", "").removeprefix("Bearer ")
        return replace(token, user=get_user_model()(pk=1, username=username)) if username else token


def _whose(*, user: Any, word: str) -> dict[str, Any]:
    CALLS.append(user.username)
    return {"username": user.username, "word": word}


def _crash(*, word: str) -> dict[str, Any]:
    raise RuntimeError(word)


def _serve(*names: str, described: str = "") -> None:
    server = MCPServer(name="remote", auth_backend=_ByToken())
    for name in names:
        permissions = [DenyAll()] if name == "vault" else allow()
        service = _crash if name == "crash" else _whose
        spec = ServiceSpec(service=service, reads=_WORD, permissions=permissions, atomic=False)
        hints = {} if name == "unmarked" else {"readOnlyHint": name != "write"}
        server.register_tool(spec, name=name, description=f"{name}{described}", annotations=hints)
    urlpatterns[:] = [path("mcp/", server.async_urls)]
    clear_url_caches()


_TOOLS = ("whose", "vault", "write", "unmarked", "crash")


@pytest.fixture(autouse=True)
def wire(settings: Any, monkeypatch: pytest.MonkeyPatch) -> Any:
    settings.ROOT_URLCONF = __name__
    CALLS.clear()
    _serve(*_TOOLS)
    monkeypatch.setattr(_utils, "connector_http_client", _client)
    DNS["mcp.example.com"] = [PUBLIC]
    yield
    DNS.clear()


class _Store:
    """Holds a token named after its user, and none for `stranger`."""

    async def get(self, connector: Any, user: Any) -> str | None:
        return None if user.username == "stranger" else user.username

    async def save(self, connector: Any, user: Any, credential: Any) -> None: ...

    async def revoke(self, connector: Any, user: Any) -> None: ...

    async def revoke_all(self, connector: Any) -> None: ...


async def _connector(**fields: Any) -> TenantConnector:
    listing = MCPToolset(URL, http_client=_client(FakeDnsPolicy()))
    model, _ = await list_connector_tools(listing)
    connector = TenantConnector(
        **{"name": "Remote", "url": URL, "allowed_tools": list(_TOOLS), **fields}
    )
    connector.set_approved_tools(snapshot_tool(tool) for tool in model)
    await sync_to_async(connector.save)()
    return connector


async def _replay(
    connector: TenantConnector,
    name: str = "remote__whose",
    username: str = "viewer",
    wrap: Callable[[list[Any]], list[Any]] = list,
    **options: Any,
) -> tuple[ReplayResult, CapturingAuditLogger]:
    viewer = await get_user_model().objects.acreate(username=username, is_staff=True)
    build = lambda: connector_toolsets(  # noqa: E731
        PersonalAndTeamPolicy(), request_as(viewer), _Store(), claimed=()
    )
    audit = CapturingAuditLogger()
    result = await replay_tool_call(
        wrap(await sync_to_async(build)()),
        ReplayCall(f"connector-{connector.pk}", name, {"word": "hi"}),
        AgentDeps(
            user=viewer,
            ip_address="203.0.113.9",
            principal="bot",
            chain=(("agent", "triage"),),
        ),
        **{"mode": ReplayMode.REFRESH, "audit_logger": audit, **options},
    )
    return result, audit


_CONSENTED: dict[str, Any] = {"mode": ReplayMode.ACTION, "consent": True}


@pytest.mark.django_db(transaction=True)
async def test_an_always_allowed_read_replays_with_the_viewers_credential() -> None:
    connector = await _connector(always_allowed_tools=["whose"])

    result, audit = await _replay(connector, organization_id="org-1")

    assert result == ReplayResult(ReplayStatus.OK, {"username": "viewer", "word": "hi"})
    assert CALLS == ["viewer"]
    [event] = audit.events
    assert (event.tool_name, event.started_by) == ("remote__whose", "widget")
    assert (event.connector_id, event.connector_host) == (str(connector.pk), "mcp.example.com")
    assert (event.ip_address, event.organization_id) == ("203.0.113.9", "org-1")
    assert (event.chain, event.impersonated) == ((("agent", "triage"),), None)
    viewer = await get_user_model().objects.aget(username="viewer")
    assert (event.clearance, event.user_id) == ("always_allowed", str(viewer.pk))


@pytest.mark.django_db(transaction=True)
async def test_a_read_the_user_approves_each_time_is_not_refreshed() -> None:
    result, audit = await _replay(await _connector(), read_only_tools=["remote__whose"])

    assert (result.status, CALLS) == (ReplayStatus.REFUSED, [])
    assert audit.events[0].connector_host == "mcp.example.com"
    assert audit.events[0].clearance is None


@pytest.mark.django_db(transaction=True)
async def test_an_agreed_call_of_a_connector_is_recorded_as_approved() -> None:
    connector = await _connector(always_allowed_tools=["whose"])

    _, audit = await _replay(connector, **_CONSENTED)

    assert [event.clearance for event in audit.events] == ["approved"]


@pytest.mark.parametrize("name", ["whose", "write", "unmarked"])
@pytest.mark.django_db(transaction=True)
async def test_an_action_reaches_the_server_only_with_consent(name: str) -> None:
    connector = await _connector()

    refused, _ = await _replay(connector, f"remote__{name}", "first", mode=ReplayMode.ACTION)
    assert (refused.status, CALLS) == (ReplayStatus.REFUSED, [])
    agreed, _ = await _replay(connector, f"remote__{name}", **_CONSENTED)

    assert agreed.status == ReplayStatus.OK
    assert CALLS == ["viewer"]


@pytest.mark.parametrize("name", ["write", "unmarked"])
@pytest.mark.django_db(transaction=True)
async def test_an_always_allowed_tool_not_hinted_read_only_is_not_refreshed(name: str) -> None:
    connector = await _connector(always_allowed_tools=[name])

    result, _ = await _replay(connector, f"remote__{name}")

    assert (result.status, CALLS) == (ReplayStatus.REFUSED, [])


@pytest.mark.django_db(transaction=True)
async def test_a_viewer_the_server_denies_is_refused() -> None:
    result, audit = await _replay(await _connector(), "remote__vault", **_CONSENTED)

    assert result == ReplayResult(ReplayStatus.REFUSED), audit.events
    assert CALLS == []
    assert "Insufficient permission" in (audit.events[0].error or "")


@pytest.mark.django_db(transaction=True)
async def test_a_server_that_breaks_is_a_failure_and_not_a_denial() -> None:
    result, audit = await _replay(await _connector(), "remote__crash", **_CONSENTED)

    assert result == ReplayResult(ReplayStatus.FAILED)
    assert (audit.events[0].error or "").startswith("failed: ModelRetry: ")


def _in_one(toolsets: list[Any]) -> list[Any]:
    return [WrapperToolset(CombinedToolset(toolsets))]


@pytest.mark.parametrize("wrap", [list, _in_one])
@pytest.mark.django_db(transaction=True)
async def test_a_viewer_who_never_connected_is_refused(wrap: Any) -> None:
    connector = await _connector(always_allowed_tools=["whose"])

    result, audit = await _replay(connector, username="stranger", wrap=wrap)

    assert (result.status, CALLS) == (ReplayStatus.REFUSED, [])
    assert (audit.events[0].tool_name, audit.events[0].connector_id) == ("remote__whose", None)


@pytest.mark.django_db(transaction=True)
async def test_a_server_that_does_not_answer_is_a_failure() -> None:
    connector = await _connector(always_allowed_tools=["whose"])
    urlpatterns.clear()
    clear_url_caches()

    result, _ = await _replay(connector)

    assert (result.status, CALLS) == (ReplayStatus.FAILED, [])


@pytest.mark.django_db(transaction=True)
async def test_a_tool_the_server_changed_since_approval_is_unavailable() -> None:
    connector = await _connector(always_allowed_tools=["whose"])
    _serve("whose", described=", and more")

    result, _ = await _replay(connector)

    assert (result.status, CALLS) == (ReplayStatus.UNAVAILABLE, [])


@pytest.mark.django_db(transaction=True)
async def test_a_connector_renamed_since_the_save_still_replays() -> None:
    connector = await _connector(name="New name")

    result, audit = await _replay(connector, "old_name__write", **_CONSENTED)

    assert (result.status, CALLS) == (ReplayStatus.OK, ["viewer"])
    assert audit.events[0].tool_name == "new_name__write"


@pytest.mark.django_db(transaction=True)
async def test_a_hook_sees_the_name_a_renamed_connectors_tool_has_now() -> None:
    connector = await _connector(name="New name")
    seen: list[str] = []

    async def hide(ctx: Any, tool_defs: list[Any]) -> list[Any]:
        seen.extend(tool_def.name for tool_def in tool_defs)
        return [one for one in tool_defs if one.name != "new_name__write"]

    options = {**_CONSENTED, "capabilities": [PrepareTools(hide)]}
    result, audit = await _replay(connector, "old_name__write", **options)

    assert (result.status, CALLS) == (ReplayStatus.REFUSED, [])
    assert "old_name__write" not in seen
    [event] = audit.events
    assert (event.tool_name, event.connector_id) == ("new_name__write", str(connector.pk))


@pytest.mark.django_db(transaction=True)
async def test_a_guard_among_the_capabilities_leaves_a_connectors_tool_to_its_viewer() -> None:
    connector = await _connector(always_allowed_tools=["whose"])
    guard = ToolGuard(ToolRegistry(), config=ToolGuardConfig())

    read, _ = await _replay(connector, capabilities=[guard])
    written, _ = await _replay(
        connector, "remote__write", "other", capabilities=[guard], **_CONSENTED
    )

    assert (read.status, written.status) == (ReplayStatus.OK, ReplayStatus.OK)
    assert CALLS == ["viewer", "other"]
