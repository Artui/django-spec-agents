from __future__ import annotations

import ast
import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from django.db.models import Q

from django_spec_agents.routines import RoutineFiringRefusedError, authorize_firing
from tests.named_agents.testapp.models import TeamAgent
from tests.routines.testapp.models import TeamRoutine

DOCS = Path(__file__).parents[2] / "docs"
PAGE = (DOCS / "routines.md").read_text()


def _documented(name: str) -> Any:
    found: dict[str, Any] = {"Routine": TeamRoutine, "Q": Q}
    for block in re.findall(r"^```python\n(.*?)^```", PAGE, re.M | re.S):
        if "RoutinesPolicy" in block:
            tree = ast.parse(block)
            tree.body = [n for n in tree.body if getattr(n, "name", "").endswith("Policy")]
            exec(compile(tree, "routines.md", "exec"), found)  # noqa: S102
    return found[name]()


def _duty(**team: Any) -> Any:
    return TeamRoutine(agent_id="support", actor="triage", team=SimpleNamespace(**team))


@pytest.mark.django_db
def test_the_pages_team_policy_lets_a_standing_duty_fire(triage: TeamAgent, sponsor: Any) -> None:
    TeamAgent.objects.update(charter_tools=["refund"])
    policy = _documented("TeamRoutinesPolicy")

    assert authorize_firing(policy, _duty(is_active=True)) == sponsor
    with pytest.raises(RoutineFiringRefusedError):
        authorize_firing(policy, _duty(is_active=False))


@pytest.mark.django_db
def test_the_pages_first_policy_refuses_a_standing_duty(triage: TeamAgent) -> None:
    TeamAgent.objects.update(charter_tools=["refund"])

    with pytest.raises(RoutineFiringRefusedError):
        authorize_firing(_documented("OwnRoutinesPolicy"), _duty(is_active=True))


def test_no_page_holds_an_include_the_formatter_broke() -> None:
    broken = [page.name for page in DOCS.rglob("*.md") if "--8 <" in page.read_text()]

    assert broken == []
    migration = "tests/routines/migrated/migrations/0002_routine_requester_and_actor.py"
    assert f'\n--8<-- "{migration}"\n' in PAGE
