from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import pytest
from asgiref.sync import async_to_sync

from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.named_agents.utils import sponsor_answers
from django_spec_agents.persistence.types.child_lineage_record import ChildLineageRecord
from django_spec_agents.persistence.types.conversation import Conversation
from django_spec_agents.persistence.types.thread_ref import ThreadRef
from django_spec_agents.work_items import WorkRefusedError
from django_spec_agents.work_items.utils import authorize_chain
from tests.named_agents.testapp.models import TeamAgent, TeamPolicy, TeamWork
from tests.work_items.runner import request_of

# The store writes through `sync_to_async`.
pytestmark = pytest.mark.django_db(transaction=True)


async def _async_delegate(self: Any, chain: Sequence[Any], agent: Any) -> bool:
    return True


async def _async_sponsor_valid(self: Any, agent: Any) -> bool:
    return True


def _never_awaited(recwarn: pytest.WarningsRecorder) -> list[str]:
    return [str(w.message) for w in recwarn if "never awaited" in str(w.message)]


def test_an_awaitable_sponsor_valid_leaves_the_agent_with_no_sponsor(
    triage: TeamAgent, monkeypatch: pytest.MonkeyPatch, recwarn: pytest.WarningsRecorder
) -> None:
    monkeypatch.setattr(TeamPolicy, "sponsor_valid", _async_sponsor_valid)

    assert sponsor_answers(triage) is False
    assert _never_awaited(recwarn) == []


def test_an_awaitable_sponsor_valid_opens_no_thread_to_the_sponsor(
    triage: TeamAgent,
    ana: Any,
    sponsor: Any,
    monkeypatch: pytest.MonkeyPatch,
    recwarn: pytest.WarningsRecorder,
) -> None:
    monkeypatch.setattr(TeamPolicy, "sponsor_valid", _async_sponsor_valid)
    store = DefaultConversationStore(scope="support", agent_model=TeamAgent)
    lineage = ChildLineageRecord(ThreadRef("p"), 1, [], chain=[["agent", "triage"]])
    child = Conversation("c1", [], parent=ThreadRef("p"), lineage=lineage)
    async_to_sync(store.save)(child, request=request_of(ana))

    assert async_to_sync(store.load)("c1", request=request_of(sponsor)) is None
    assert _never_awaited(recwarn) == []


def test_an_awaitable_can_delegate_hands_over_no_work(
    triage: TeamAgent,
    ana: Any,
    monkeypatch: pytest.MonkeyPatch,
    recwarn: pytest.WarningsRecorder,
) -> None:
    monkeypatch.setattr(TeamPolicy, "can_delegate", _async_delegate)
    chain = (("agent", "triage"), ("user", str(ana.pk)))

    with pytest.raises(WorkRefusedError, match="takes no work from this chain"):
        authorize_chain(TeamWork, chain, "support")
    assert _never_awaited(recwarn) == []
