from __future__ import annotations

from pydantic_ai_harness.step_persistence import InMemoryStepStore, StepStore

from django_spec_agents.persistence.types.approval_claiming import ApprovalClaiming


def test_a_step_store_without_claims_is_still_a_step_store() -> None:
    store = InMemoryStepStore()

    assert isinstance(store, StepStore)
    assert not isinstance(store, ApprovalClaiming)
