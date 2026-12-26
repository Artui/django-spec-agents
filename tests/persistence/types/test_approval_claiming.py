from __future__ import annotations

from pydantic_ai_harness.step_persistence import InMemoryStepStore, StepStore

from django_spec_agents.persistence.types.approval_claiming import ApprovalClaiming


def test_a_step_store_without_claims_is_still_a_step_store() -> None:
    store = InMemoryStepStore()

    assert isinstance(store, StepStore)
    assert not isinstance(store, ApprovalClaiming)


def test_a_store_that_cannot_reopen_is_told_apart_by_the_method() -> None:
    class ThreeMethods(InMemoryStepStore):
        async def claim_approval(self) -> None: ...
        async def release_approval(self) -> None: ...
        async def settle_approval(self) -> None: ...

    store = ThreeMethods()

    assert callable(getattr(store, "claim_approval", None))
    assert not callable(getattr(store, "reopen_approval", None))
    assert not isinstance(store, ApprovalClaiming)
