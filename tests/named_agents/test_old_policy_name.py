from __future__ import annotations

from typing import Any

import pytest
from asgiref.sync import async_to_sync
from django.core.exceptions import ImproperlyConfigured

from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.named_agents.named_agent_resolver import NamedAgentResolver
from django_spec_agents.named_agents.resolve_named_agent import resolve_named_agent
from django_spec_agents.persistence.types.child_lineage_record import ChildLineageRecord
from django_spec_agents.persistence.types.conversation import Conversation
from django_spec_agents.persistence.types.thread_ref import ThreadRef
from tests.named_agents.testapp.models import TeamAgent, TeamPolicy
from tests.work_items.runner import request_of

# The store writes through `sync_to_async`.
pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def old_policy(monkeypatch: pytest.MonkeyPatch) -> None:
    """The host's own rule has the old name, and its base class admits every steward."""
    monkeypatch.setattr(TeamPolicy, "sponsor_valid", lambda *_: False, raising=False)


@pytest.mark.usefixtures("old_policy")
def test_an_agent_whose_policy_has_the_old_name_does_not_act(triage: TeamAgent) -> None:
    with pytest.raises(ImproperlyConfigured, match="TeamPolicy.sponsor_valid is called steward_"):
        resolve_named_agent(TeamAgent, "triage")


@pytest.mark.usefixtures("old_policy")
def test_a_policy_with_the_old_name_opens_no_thread_to_the_steward(
    triage: TeamAgent, ana: Any, steward: Any
) -> None:
    store = DefaultConversationStore(scope="support", agent_model=TeamAgent)
    lineage = ChildLineageRecord(ThreadRef("p"), 1, [], chain=[["agent", "triage"]])
    child = Conversation("c1", [], parent=ThreadRef("p"), lineage=lineage)
    async_to_sync(store.save)(child, request=request_of(ana))

    with pytest.raises(ImproperlyConfigured, match="TeamPolicy.sponsor_valid is called steward_"):
        async_to_sync(store.load)("c1", request=request_of(steward))


def test_a_resolver_that_overrides_the_old_name_names_no_steward(triage: TeamAgent) -> None:
    class OldResolver(NamedAgentResolver):
        def sponsor_id(self, handle: str) -> str | None:
            return None

    with pytest.raises(ImproperlyConfigured, match="OldResolver.sponsor_id is called steward_id"):
        OldResolver(TeamAgent).steward_id("triage")
