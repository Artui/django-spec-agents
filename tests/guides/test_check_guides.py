from __future__ import annotations

from typing import Any

from django_spec_agents.guides import Guide, check_guides
from django_spec_agents.guides.utils import render_guide

MOVE = Guide("move-slot", "Use to move.", "Week first.", tools=("navigate_to_route", "move_slot"))


def _ids(guides: list[Guide], **options: Any) -> list[str]:
    return [error.id or "" for error in check_guides(guides, **options)]


def test_a_guide_naming_a_tool_nothing_provides_is_e004() -> None:
    [error] = check_guides([MOVE], tool_names={"navigate_to_route"})

    assert error.id == "django_spec_agents.E004"
    assert "'move-slot'" in error.msg
    assert "move_slot." in error.msg


def test_a_guide_naming_a_declared_client_tool_passes() -> None:
    assert check_guides([MOVE], tool_names={"navigate_to_route", "move_slot"}) == []


def test_a_guide_named_as_a_reserved_skill_is_e005() -> None:
    guide = Guide("standup", "d", "b")

    assert _ids([guide], tool_names=(), reserved_names={"standup"}) == ["django_spec_agents.E005"]
    assert _ids([guide], tool_names=()) == []


def test_a_guide_named_as_the_bundled_create_skill_is_e005() -> None:
    assert _ids([Guide("create-skill", "d", "b")], tool_names=()) == ["django_spec_agents.E005"]


def test_an_auto_load_guide_over_the_budget_is_e006() -> None:
    guide = Guide("big", "d", "x" * 40, routes=("agenda",), auto_load=True)
    size = len(render_guide(guide))

    assert _ids([guide], tool_names=(), budget=size - 1) == ["django_spec_agents.E006"]
    assert _ids([guide], tool_names=(), budget=size) == []


def test_a_deferred_guide_over_the_budget_passes() -> None:
    guide = Guide("big", "d", "x" * 40, routes=("agenda",))

    assert _ids([guide], tool_names=(), budget=1) == []
