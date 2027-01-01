from __future__ import annotations

import json
from dataclasses import FrozenInstanceError, dataclass, replace

import pytest
from pydantic import TypeAdapter
from pydantic_ai.messages import ModelMessagesTypeAdapter, ModelRequest, ToolReturnPart

from django_spec_agents.child_sessions.types.child_session_receipt import ChildSessionReceipt

PLAIN = (
    '{"agent_id":"support","thread_id":"c-1","run_id":null,"note":"Accepted.","handle":"triage"}'
)
NAMED = PLAIN.removesuffix("}") + ',"shown_name":"Weekly report"}'


def test_a_receipt_stored_before_it_had_a_handle_still_reads() -> None:
    stored = b'{"agent_id": "support", "thread_id": "c-1", "run_id": null, "note": "Accepted."}'

    receipt = TypeAdapter(ChildSessionReceipt).validate_json(stored)

    assert receipt == ChildSessionReceipt("support", "c-1", None, "Accepted.")
    assert receipt.handle is None


@pytest.mark.parametrize(
    ("name", "payload"), [({}, PLAIN), ({"shown_name": "Weekly report"}, NAMED)]
)
def test_the_name_is_in_the_payload_only_when_there_is_one(
    name: dict[str, str], payload: str
) -> None:
    receipt = replace(ChildSessionReceipt("support", "c-1", None, "Accepted.", "triage"), **name)
    part = ToolReturnPart("delegate_to", receipt, "call-1")

    assert part.model_response_str() == payload
    stored = ModelMessagesTypeAdapter.dump_json([ModelRequest([part])]).decode()
    assert f'"content":{payload}' in stored
    adapter = TypeAdapter(ChildSessionReceipt)
    assert adapter.dump_json(receipt).decode() == payload
    assert adapter.validate_json(payload) == receipt


def test_a_receipt_stays_frozen() -> None:
    receipt = ChildSessionReceipt("support", "c-1", None)

    with pytest.raises(FrozenInstanceError):
        receipt.handle = "triage"  # ty: ignore[invalid-assignment]


def test_a_plain_dataclass_subclass_still_serialises() -> None:
    @dataclass(frozen=True)
    class Own(ChildSessionReceipt):
        team: str = "north"

    receipt = Own("support", "c-1", None, "Accepted.")

    assert receipt.shown_name is None
    assert json.loads(ToolReturnPart("delegate_to", receipt, "call-1").model_response_str()) == {
        "agent_id": "support",
        "thread_id": "c-1",
        "run_id": None,
        "note": "Accepted.",
        "handle": None,
    }
