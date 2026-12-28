from __future__ import annotations

import copy
import pickle
from collections.abc import Callable
from dataclasses import fields
from typing import Any

import pytest
from pydantic_ai.messages import ToolReturnPart
from pydantic_ai_harness import CodeMode

from django_spec_agents.connectors import ConnectorLimitError, ConnectorLimits
from docs.examples.connector_limit_words import WORDS, WordConnectorLimits
from tests.connectors.test_connector_call_limits import (
    BIG,
    SLOW,
    _one_call_each,
    _run_all_three,
)
from tests.connectors.test_connector_toolset import (
    _Script,
    wire,  # noqa: F401 - the autouse fixture that serves the tools in process
)


@pytest.mark.django_db(transaction=True)
async def test_the_pages_recipe_words_each_limit_by_call_and_leaves_the_servers_refusal(
    member: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    said: dict[str, str] = {}
    recipe = WordConnectorLimits(say=said.__setitem__)

    result, _ = await _run_all_three(member, monkeypatch, _one_call_each(), [recipe])

    returned = {
        part.tool_name: part.tool_call_id
        for message in result.all_messages()
        for part in message.parts
        if isinstance(part, ToolReturnPart)
    }
    assert len(returned) == 3
    assert said == {
        returned[SLOW]: WORDS["call_timeout"],
        returned[BIG]: WORDS["max_result_bytes"],
    }


@pytest.mark.django_db(transaction=True)
async def test_the_pages_recipe_words_a_limit_met_from_a_code_mode_sandbox(
    member: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    said: list[str] = []
    recipe = WordConnectorLimits(say=lambda _, words: said.append(words))
    script = _Script([("run_code", {"code": f"await {SLOW}()"})])

    await _run_all_three(member, monkeypatch, script, [recipe, CodeMode()])

    assert said == [WORDS["call_timeout"]]


def test_every_limit_the_recipe_words_is_a_field_of_the_limits() -> None:
    assert set(WORDS) <= {field.name for field in fields(ConnectorLimits)}


@pytest.mark.parametrize(
    "carry", [lambda e: pickle.loads(pickle.dumps(e)), copy.copy, copy.deepcopy]
)
def test_a_carried_error_keeps_its_limit(
    carry: Callable[[ConnectorLimitError], ConnectorLimitError],
) -> None:
    carried = carry(ConnectorLimitError("too slow", "call_timeout"))

    assert type(carried) is ConnectorLimitError
    assert (str(carried), carried.message, carried.limit) == (
        "too slow",
        "too slow",
        "call_timeout",
    )
