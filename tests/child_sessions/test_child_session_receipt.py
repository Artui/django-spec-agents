from __future__ import annotations

from pydantic import TypeAdapter

from django_spec_agents.child_sessions.types.child_session_receipt import ChildSessionReceipt


def test_a_receipt_stored_before_it_had_a_handle_still_reads() -> None:
    stored = b'{"agent_id": "support", "thread_id": "c-1", "run_id": null, "note": "Accepted."}'

    receipt = TypeAdapter(ChildSessionReceipt).validate_json(stored)

    assert receipt == ChildSessionReceipt("support", "c-1", None, "Accepted.")
    assert receipt.handle is None
