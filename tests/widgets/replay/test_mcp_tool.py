from __future__ import annotations

from typing import Any

import pytest
from django.contrib.auth import get_user_model
from django_service_specs import Parameter, Parameters, ServiceSpec
from django_spec_mcp import MCPServer
from pydantic_ai.toolsets import AbstractToolset

from django_spec_agents import AgentDeps
from django_spec_agents.integrations.mcp import MCPToolset
from django_spec_agents.widgets.replay_tool_call import replay_tool_call
from django_spec_agents.widgets.types.replay_call import ReplayCall
from django_spec_agents.widgets.types.replay_mode import ReplayMode
from django_spec_agents.widgets.types.replay_result import ReplayResult
from django_spec_agents.widgets.types.replay_status import ReplayStatus
from tests.connectors.conftest import request_as
from tests.policy.audit.capturing_audit_logger import CapturingAuditLogger
from tests.spec_tools.kernel_specs import DenyAll, allow

CALLS: list[str] = []
VIEW = "ui://local/board"
_CONSENTED: dict[str, Any] = {"mode": ReplayMode.ACTION, "consent": True}


def _whose(*, user: Any, word: str) -> dict[str, Any]:
    CALLS.append(user.username)
    return {"username": user.username, "word": word}


_TOOLS: dict[str, dict[str, Any]] = {
    "whose": {"readOnlyHint": True},
    "secret": {"readOnlyHint": True},
    "write": {"readOnlyHint": False, "destructiveHint": False},
    "unmarked": {},
}


def _bridge(user: Any) -> AbstractToolset[Any]:
    server = MCPServer(name="local")
    for name, hints in _TOOLS.items():
        spec = ServiceSpec(
            service=_whose,
            reads=Parameters.of(Parameter("word", "string", required=True)),
            permissions=[DenyAll()] if name == "secret" else allow(),
            atomic=False,
        )
        server.register_tool(spec, name=name, description=name, annotations=hints)
    return MCPToolset(server, request_as(user))


async def _replay(name: str, **options: Any) -> tuple[ReplayResult, CapturingAuditLogger]:
    CALLS.clear()
    viewer = get_user_model()(pk=2, username="viewer")
    audit = CapturingAuditLogger()
    result = await replay_tool_call(
        [_bridge(viewer)],
        ReplayCall("mcp", name, {"word": "hi"}),
        AgentDeps(user=viewer),
        **{"mode": ReplayMode.REFRESH, "audit_logger": audit, **options},
    )
    return result, audit


@pytest.mark.django_db(transaction=True)
async def test_a_bridged_read_replays_as_the_viewer() -> None:
    result, audit = await _replay("whose")

    assert result == ReplayResult(ReplayStatus.OK, {"username": "viewer", "word": "hi"})
    assert CALLS == ["viewer"]
    assert [event.success for event in audit.events] == [True]


@pytest.mark.django_db(transaction=True)
async def test_a_viewer_the_bridged_spec_denies_is_refused() -> None:
    result, audit = await _replay("secret")

    assert (result, CALLS) == (ReplayResult(ReplayStatus.REFUSED), [])
    assert (audit.events[0].error or "").startswith("refused: PermissionDenied: ")


@pytest.mark.parametrize("name", ["write", "unmarked"])
@pytest.mark.django_db(transaction=True)
async def test_a_tool_not_hinted_read_only_needs_an_action_and_consent(name: str) -> None:
    assert (await _replay(name, consent=True))[0].status == ReplayStatus.REFUSED
    assert CALLS == []
    assert (await _replay(name, mode=ReplayMode.ACTION))[0].status == ReplayStatus.REFUSED
    assert CALLS == []

    assert (await _replay(name, **_CONSENTED))[0].status == ReplayStatus.OK
    assert CALLS == ["viewer"]


@pytest.mark.django_db(transaction=True)
async def test_a_tool_the_host_names_read_only_is_refreshed() -> None:
    result, _ = await _replay("unmarked", read_only_tools=["unmarked"])

    assert (result.status, CALLS) == (ReplayStatus.OK, ["viewer"])


@pytest.mark.django_db(transaction=True)
async def test_a_tool_the_server_no_longer_has_is_unavailable() -> None:
    result, audit = await _replay("gone")

    assert (result.status, CALLS) == (ReplayStatus.UNAVAILABLE, [])
    assert (audit.events[0].tool_name, audit.events[0].success) == ("gone", False)
