from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from django.contrib.auth.models import AnonymousUser
from django.core.exceptions import PermissionDenied
from django.http import HttpRequest
from django.test import RequestFactory

from django_spec_agents import AgentDeps
from django_spec_agents.integrations.mcp import MCPToolset
from tests.integrations.mcp_server import scalar_server, server


def _request() -> HttpRequest:
    request = RequestFactory().post("/agent/")
    request.user = AnonymousUser()  # type: ignore[attr-defined]
    return request


def _ctx() -> Any:
    return SimpleNamespace(deps=AgentDeps(user=AnonymousUser(), principal="bot"))


async def test_a_run_with_a_principal_is_offered_no_tool() -> None:
    assert await MCPToolset(scalar_server, _request()).get_tools(_ctx()) == {}


async def test_a_run_with_a_principal_is_told_of_no_missing_tool() -> None:
    assert await MCPToolset(server, _request()).get_instructions(_ctx()) is None


async def test_a_run_with_a_principal_may_call_no_tool() -> None:
    toolset = MCPToolset(scalar_server, _request())

    with pytest.raises(PermissionDenied, match="name_the_ledger"):
        await toolset.call_tool("name_the_ledger", {}, _ctx(), None)
