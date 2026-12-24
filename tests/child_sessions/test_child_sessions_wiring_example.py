from __future__ import annotations

import importlib.util
import pathlib
import sys
from types import ModuleType

import pytest

from django_spec_agents.child_sessions.types.inbound_kind import InboundKind
from django_spec_agents.persistence.types.conversation import Conversation
from django_spec_agents.persistence.types.thread_ref import ThreadRef
from tests.request_helpers import authed_request

EXAMPLE = (
    pathlib.Path(__file__).resolve().parents[2] / "docs" / "examples" / "child_sessions_wiring.py"
)


@pytest.fixture
def wiring() -> ModuleType:
    spec = importlib.util.spec_from_file_location("child_sessions_wiring", EXAMPLE)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    try:
        spec.loader.exec_module(module)
        yield module
    finally:
        del sys.modules[spec.name]


def test_the_server_carries_the_toolset_and_the_runner_is_built_only_on_first_use(
    wiring: ModuleType,
) -> None:
    assert wiring.server.toolsets == [wiring.children]
    assert wiring.runner._built is None

    assert wiring.runner.server is wiring.server
    assert wiring.runner._built is not None


@pytest.mark.django_db(transaction=True)
async def test_a_report_wakes_the_idle_parent_through_the_late_bound_runner_marked(
    wiring: ModuleType,
) -> None:
    request = authed_request("7")
    store = wiring.inbound_queue.conversations["support"]
    await store.save(Conversation("p1", owner_id="7"), request=request)

    await wiring.inbound_queue.enqueue(
        ThreadRef("p1", "support"),
        InboundKind.REPORT,
        {"text": "Found 3.", "outcome": "ok"},
        request=request,
        sender=ThreadRef("c1", "research"),
    )

    [start] = wiring.runner.starts
    assert start["thread_id"] == "p1"
    assert start["prompt_metadata"] == {"origin": "wake"}
