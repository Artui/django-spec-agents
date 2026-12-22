from __future__ import annotations

from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

import pytest
from asgiref.sync import async_to_sync
from django.contrib.auth.models import AnonymousUser
from django.db.models import Model
from django_service_specs import PrincipalUnavailable

from django_spec_agents.contrib.agent_users.models import AgentUser
from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.contrib.store.models import StoredConversation
from django_spec_agents.persistence.anonymous_operation_error import AnonymousOperationError
from django_spec_agents.persistence.types.child_lineage_record import ChildLineageRecord
from django_spec_agents.persistence.types.conversation import Conversation
from django_spec_agents.persistence.types.thread_ref import ThreadRef
from django_spec_agents.work_items.enqueue_work import enqueue_work
from tests.headless.task_worker import TaskWorker
from tests.named_agents.testapp.models import TeamAgent, TeamWork
from tests.widgets.record.test_widget_databases import copy_to_second, locks  # noqa: F401
from tests.work_items.runner import StoreRunner, named, request_of

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def stranger(db: None, django_user_model: Any) -> Any:
    return django_user_model.objects.create_user(username="stranger", email="x@example.com")


@pytest.fixture
def thread_id(worker: TaskWorker, runner: StoreRunner, triage: TeamAgent, ana: Any) -> str:
    item = enqueue_work(TeamWork, "triage", "Go.", [("user", ana.pk)])
    assert item.queue_run_id is not None
    worker.run(item.queue_run_id)
    return item.thread_id


def _opened(thread_id: str, user: Any, *, scope: str = "support", on: bool = True) -> bool:
    store = DefaultConversationStore(scope=scope, agent_model=TeamAgent if on else None)
    found = async_to_sync(store.load)(thread_id, request=request_of(user))
    return found is not None


def test_the_person_and_the_sponsor_open_a_work_items_thread_and_no_one_else(
    thread_id: str, ana: Any, sponsor: Any, stranger: Any
) -> None:
    assert _opened(thread_id, ana)
    assert _opened(thread_id, sponsor)
    assert not _opened(thread_id, stranger)
    assert not _opened(thread_id, sponsor, scope="research")


def test_an_agents_identity_user_does_not_open_it(
    thread_id: str, triage: TeamAgent, django_user_model: Any
) -> None:
    bot_user = django_user_model.objects.create_user(username="triage-bot")
    AgentUser.objects.create(user=bot_user, identity_key=triage.identity_key)

    assert not _opened(thread_id, bot_user)


def test_every_person_in_the_chain_opens_it(thread_id: str, stranger: Any, ana: Any) -> None:
    row = StoredConversation.objects.get(thread_id=thread_id)
    chain = [["agent", "triage"], ["user", str(stranger.pk)], ["user", str(ana.pk)]]
    row.lineage = {**(row.lineage or {}), "chain": chain}
    row.save()

    assert _opened(thread_id, stranger)


def test_an_agents_handle_is_never_read_as_a_persons_id(
    worker: TaskWorker, runner: StoreRunner, ana: Any, sponsor: Any, stranger: Any
) -> None:
    named(str(stranger.pk), sponsor, agent_id="support")
    item = enqueue_work(TeamWork, str(stranger.pk), "Go.", [("user", ana.pk)])
    assert item.queue_run_id is not None
    worker.run(item.queue_run_id)

    assert _opened(item.thread_id, sponsor)
    assert not _opened(item.thread_id, stranger)


def test_with_the_option_off_only_the_owner_opens_it(
    thread_id: str, ana: Any, sponsor: Any
) -> None:
    assert _opened(thread_id, ana, on=False)
    assert not _opened(thread_id, sponsor, on=False)


@pytest.mark.parametrize("lost", ["left", "gone", "replaced"])
def test_a_sponsor_who_no_longer_answers_for_the_agent_does_not_open_it(
    thread_id: str, sponsor: Any, stranger: Any, lost: str
) -> None:
    if lost == "left":
        type(sponsor).objects.filter(pk=sponsor.pk).update(email="")
    elif lost == "gone":
        TeamAgent.objects.all().delete()
    else:
        TeamAgent.objects.update(sponsor=stranger)

    assert not _opened(thread_id, sponsor)


@pytest.mark.parametrize("chain", [[], [["client", "triage"], ["user", "0"]]])
def test_a_child_that_acts_for_no_named_agent_opens_to_its_owner_alone(
    triage: TeamAgent, ana: Any, sponsor: Any, chain: list[list[str]]
) -> None:
    store = DefaultConversationStore(scope="support", agent_model=TeamAgent)
    lineage = ChildLineageRecord(ThreadRef("p"), 1, [], chain=chain)
    child = Conversation("c1", [], parent=ThreadRef("p"), lineage=lineage)
    async_to_sync(store.save)(child, request=request_of(ana))

    assert _opened("c1", ana)
    assert not _opened("c1", sponsor)


def test_an_ordinary_thread_opens_to_its_owner_alone(
    triage: TeamAgent, ana: Any, sponsor: Any
) -> None:
    store = DefaultConversationStore(scope="support", agent_model=TeamAgent)
    async_to_sync(store.save)(Conversation("c1", []), request=request_of(ana))

    assert _opened("c1", ana)
    assert not _opened("c1", sponsor)


def test_an_anonymous_reader_is_refused_or_finds_nothing(
    thread_id: str,
) -> None:
    request = request_of(AnonymousUser())
    with pytest.raises(AnonymousOperationError):
        async_to_sync(DefaultConversationStore(scope="support", agent_model=TeamAgent).load)(
            thread_id, request=request
        )

    request.session = SimpleNamespace(session_key="abc")  # ty: ignore[invalid-assignment]
    open_store = DefaultConversationStore(
        scope="support", agent_model=TeamAgent, allow_anonymous=True
    )
    assert async_to_sync(open_store.load)(thread_id, request=request) is None
    del request.user
    assert async_to_sync(open_store.load)(thread_id, request=request) is None


def test_a_reader_only_opens_it(thread_id: str, ana: Any, sponsor: Any) -> None:
    store = DefaultConversationStore(scope="support", agent_model=TeamAgent)
    request = request_of(sponsor)

    assert async_to_sync(store.list)(request=request) == []
    assert async_to_sync(store.exists)(thread_id, request=request) is False
    async_to_sync(store.rename)(thread_id, "Mine", request=request)
    async_to_sync(store.unlink_parent)(thread_id, request=request)
    async_to_sync(store.delete)(thread_id, request=request)

    [row] = StoredConversation.objects.filter(thread_id=thread_id)
    assert (row.owner_id, row.title) == (str(ana.pk), "Go.")
    assert row.lineage is not None


def test_the_sponsor_cannot_run_anything_in_the_thread_they_can_read(
    thread_id: str, runner: StoreRunner, triage: TeamAgent, sponsor: Any
) -> None:
    ran = len(runner.seen)

    with pytest.raises(PrincipalUnavailable, match="Only the person this thread works for"):
        async_to_sync(runner.run)("support", thread_id, sponsor)

    [refused] = runner.seen[ran:]
    assert (refused.principal, refused.chain) == (None, ())


def test_a_sponsor_opens_no_thread_of_a_configuration_the_agent_left(
    thread_id: str, ana: Any, sponsor: Any
) -> None:
    TeamAgent.objects.update(agent_id="research")

    assert not _opened(thread_id, sponsor)
    assert _opened(thread_id, ana)


class _ReadsTheSecond:
    """Reads threads from the second database and writes them to the first."""

    def db_for_read(self, model: type[Model], **hints: Any) -> str | None:
        return "second" if model is StoredConversation else None

    def db_for_write(self, model: type[Model], **hints: Any) -> str | None:
        return "default" if model is StoredConversation else None


def test_unlinking_asks_the_written_row_for_its_chain_and_never_a_replica_behind(
    thread_id: str,
    copy_to_second: Callable[[], None],  # noqa: F811
    locks: list[tuple[str, bool]],  # noqa: F811
    settings: Any,
    ana: Any,
) -> None:
    rows = StoredConversation.objects.filter(thread_id=thread_id)
    stored = rows.get().lineage
    rows.update(lineage=None, parent_thread_id="chat")
    copy_to_second()
    rows.update(lineage=stored)
    settings.DATABASE_ROUTERS = [_ReadsTheSecond()]

    store = DefaultConversationStore(scope="support")
    async_to_sync(store.unlink_parent)(thread_id, request=request_of(ana))

    row = StoredConversation.objects.using("default").get(thread_id=thread_id)
    assert (row.lineage, row.parent_thread_id) == (stored, None)
    assert locks == [("default", True)]
