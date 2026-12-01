from __future__ import annotations

from collections.abc import Callable, Mapping
from types import SimpleNamespace
from typing import Any

import pytest
from django.contrib.auth.models import User
from django_service_specs import PermissionCheck, PermissionCheckDenied, ServiceSpec
from pydantic_ai import RunContext

from django_spec_agents.spec_tools import SpecToolset
from tests.spec_tools.test_spec_toolset import ctx_for


class _ClubMember(PermissionCheck):
    message = "Not a member of this club."

    def has_permission(self, principal: Any, spec: Any, *, view: Any) -> bool:
        return view.kwargs.get("club_pk") == "7" and view.action == "club"


def _stand_in_view(*, user: Any, request: Any, call_context: dict[str, Any]) -> Any:
    return SimpleNamespace(kwargs={"club_pk": user.username}, action=call_context["action"])


class _ClubToolset(SpecToolset):
    """Hands every call the stand-in view a DRF permission class reads off REST."""

    def call_seeds(
        self, *, ctx: RunContext[Any], tool_name: str
    ) -> Mapping[str, Callable[..., Any]]:
        return {"view": _stand_in_view}


def _club(user: Any) -> dict[str, bool]:
    """Open the club."""
    return {"open": True}


def _toolset() -> SpecToolset:
    spec = ServiceSpec(service=_club, permissions=[_ClubMember()], atomic=False)
    return _ClubToolset({"club": spec}, descriptions={"club": "Open the club."})


async def test_a_view_call_seed_reaches_a_check_reading_view_kwargs() -> None:
    result = await _toolset().call_tool("club", {}, ctx_for(User(username="7")), None)

    assert result == {"open": True}


async def test_the_check_reads_the_seeds_view_not_one_of_its_own() -> None:
    with pytest.raises(PermissionCheckDenied, match="Not a member of this club."):
        await _toolset().call_tool("club", {}, ctx_for(User(username="8")), None)
