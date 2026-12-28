from __future__ import annotations

import ast
import json
import re
from collections.abc import Callable
from datetime import time
from pathlib import Path
from typing import Any

import pytest
from pydantic_ai.tools import ToolDefinition

from django_spec_agents import routines
from django_spec_agents.policy.guard.tool_guard import ToolGuard
from django_spec_agents.policy.guard.types.tool_guard_config import ToolGuardConfig
from django_spec_agents.registry.tool_registry import ToolRegistry
from django_spec_agents.routines import (
    ROUTINE_REFUSAL_CODES,
    IntervalSchedule,
    InvalidRoutineError,
    RoutineDraft,
    WeeklySchedule,
    parse_schedule,
    pin_preapproved_tools,
)
from django_spec_agents.routines.utils import clean_draft
from django_spec_agents.types.connector_metadata_key import CONNECTOR_METADATA_KEY

DOCS = Path(__file__).parents[2] / "docs" / "routines.md"
NAME = "A routine needs a name of at most 120 characters."
AGENT = "A routine names the agent it runs in at most 255 characters."
PROMPT = "A routine needs a prompt of at most 20000 characters."
SHAPE = (
    "A schedule is {'kind': 'weekly', 'weekdays', 'at'} or {'kind': 'interval', "
    "'every_hours'}, and nothing else."
)
DAYS = "A weekly schedule's weekdays are a list of integers without repeats."
CLOCK = "A weekly schedule's time is an 'HH:MM' string."


def clean(**changes: Any) -> None:
    fields: dict[str, Any] = {
        "name": "Digest",
        "agent_id": "assistant",
        "prompt": "go",
        "schedule": IntervalSchedule(every_hours=1),
        "timezone": "UTC",
    }
    clean_draft(RoutineDraft(**(fields | changes)))


def pin(name: str) -> None:
    remote = ToolDefinition(name="gh__search", metadata={CONNECTOR_METADATA_KEY: {"id": "1"}})
    pin_preapproved_tools(ToolGuard(ToolRegistry(), config=ToolGuardConfig()), [remote], [name])


def weekly(weekdays: object, at: object) -> None:
    parse_schedule({"kind": "weekly", "weekdays": weekdays, "at": at})


@pytest.mark.parametrize(
    ("refused", "field", "code", "params", "message"),
    [
        (lambda: clean(name=" "), "name", "name_required", {"limit": 120}, NAME),
        (lambda: clean(name="x" * 121), "name", "name_too_long", {"limit": 120}, NAME),
        (lambda: clean(agent_id=""), "agent_id", "agent_required", {"limit": 255}, AGENT),
        (lambda: clean(agent_id="x" * 256), "agent_id", "agent_too_long", {"limit": 255}, AGENT),
        (lambda: clean(prompt=""), "prompt", "prompt_required", {"limit": 20_000}, PROMPT),
        (
            lambda: clean(prompt="x" * 20_001),
            "prompt",
            "prompt_too_long",
            {"limit": 20_000},
            PROMPT,
        ),
        (
            lambda: clean(timezone="Mars/Olympus"),
            "timezone",
            "timezone_unknown",
            {"timezone": "Mars/Olympus"},
            "'Mars/Olympus' is not an IANA timezone.",
        ),
        (
            lambda: parse_schedule("0 8 * * *"),
            "schedule",
            "schedule_malformed",
            {},
            "A schedule is a JSON object.",
        ),
        (lambda: parse_schedule({}), "schedule", "schedule_malformed", {}, SHAPE),
        (lambda: weekly([0, 0], "08:00"), "schedule", "weekdays_malformed", {}, DAYS),
        (
            lambda: weekly([], "08:00"),
            "schedule",
            "weekday_required",
            {},
            "A weekly schedule needs at least one weekday.",
        ),
        (
            lambda: weekly([7], "08:00"),
            "schedule",
            "weekday_out_of_range",
            {},
            "Weekdays are integers from 0 (Monday) to 6 (Sunday).",
        ),
        (lambda: weekly([0], "8:00"), "schedule", "time_malformed", {}, CLOCK),
        (lambda: weekly([0], "25:00"), "schedule", "time_malformed", {}, CLOCK),
        (
            lambda: WeeklySchedule(weekdays=frozenset({0}), at=time(8, 0, 30)),
            "schedule",
            "time_not_local_minute",
            {},
            "A weekly schedule's time is a naive wall time to the minute.",
        ),
        (
            lambda: IntervalSchedule(every_hours=0),
            "schedule",
            "interval_out_of_range",
            {"min_hours": 1, "max_hours": 8784},
            "An interval is a whole number of hours, from 1:00:00 to 366 days, 0:00:00.",
        ),
        (
            lambda: pin("delte"),
            "preapproved_tools",
            "tool_unknown",
            {"tools": ["delte"]},
            "The agent offers no tool named delte.",
        ),
        (
            lambda: pin("gh__search"),
            "preapproved_tools",
            "tool_not_grantable",
            {"tools": ["gh__search"]},
            "A routine cannot preapprove a connector's tool: gh__search.",
        ),
    ],
)
def test_a_refusal_names_the_field_the_rule_and_its_values(
    refused: Callable[[], object], field: str, code: str, params: dict[str, Any], message: str
) -> None:
    with pytest.raises(InvalidRoutineError) as caught:
        refused()

    error = caught.value
    assert (error.field, error.code, error.params) == (field, code, params)
    assert str(error) == message
    assert json.loads(json.dumps(error.params)) == params


def test_an_error_raised_with_a_message_alone_says_nothing_more() -> None:
    error = InvalidRoutineError("no")

    assert (str(error), error.field, error.code, error.params) == ("no", None, None, {})


def test_every_raise_in_the_package_gives_a_listed_code_and_every_code_is_raised() -> None:
    raises = [
        (path.name, node.exc)
        for path in sorted(Path(routines.__file__).parent.rglob("*.py"))
        for node in ast.walk(ast.parse(path.read_text()))
        if isinstance(node, ast.Raise)
        and isinstance(node.exc, ast.Call)
        and ast.unparse(node.exc.func).endswith("InvalidRoutineError")
    ]
    given: set[str] = set()
    for name, call in raises:
        code = next((word.value for word in call.keywords if word.arg == "code"), None)
        outcomes = [code.body, code.orelse] if isinstance(code, ast.IfExp) else [code]
        for outcome in outcomes:
            assert isinstance(outcome, ast.Constant), f"{name}:{call.lineno} gives no literal code"
            given.add(outcome.value)

    assert len(raises) == 16
    assert given == ROUTINE_REFUSAL_CODES


def test_the_docs_list_every_code() -> None:
    section = DOCS.read_text().partition("### Wording a refusal yourself")[2].partition("\n## ")[0]

    assert set(re.findall(r"^\| `(\w+)` \|", section, re.M)) - {"code"} == ROUTINE_REFUSAL_CODES
