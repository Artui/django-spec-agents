from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test.utils import CaptureQueriesContext

from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.persistence.types.conversation import Conversation

LABEL = "django_spec_agents_store"
BEFORE = "0011_conversation_scope"
CREATED = "0012_stored_message"
COPIED = "0013_copy_messages"
AFTER = "0014_drop_conversation_messages"

THREADS: dict[str, list[Any]] = {
    "empty": [],
    "plain": [{"id": "u1", "role": "user", "content": "hi"}, {"id": "a1", "role": "assistant"}],
    "odd": [{"id": "u1", "content": "żółć 日本  "}, None, "text", {"n": [1.5, True, {}]}, 7],
    "long": [{"id": f"m{number}", "content": str(number)} for number in range(120)],
}

pytestmark = pytest.mark.django_db(transaction=True)


def _migrate(target: str) -> None:
    MigrationExecutor(connection).migrate([(LABEL, target)])


def _objects(at: str, model: str) -> Any:
    state = MigrationExecutor(connection).loader.project_state((LABEL, at))
    return state.apps.get_model(LABEL, model).objects


def _columns(at: str) -> dict[str, Any]:
    return dict(_objects(at, "StoredConversation").values_list("thread_id", "messages"))


@pytest.fixture
def threads() -> Iterator[None]:
    try:
        _migrate(BEFORE)
        for thread_id, messages in THREADS.items():
            _objects(BEFORE, "StoredConversation").create(
                owner_id="7", thread_id=thread_id, messages=messages
            )
        yield
    finally:
        _migrate(MigrationExecutor(connection).loader.graph.leaf_nodes(LABEL)[0][1])


@pytest.mark.usefixtures("threads")
def test_every_thread_reads_back_the_same_through_the_store() -> None:
    _migrate(AFTER)

    for thread_id, messages in THREADS.items():
        fetched = DefaultConversationStore()._fetch(thread_id, "7")
        assert fetched is not None
        assert fetched.messages == messages


@pytest.mark.usefixtures("threads")
def test_unapplying_rebuilds_the_column_and_leaves_the_recency_order_alone() -> None:
    touched = dict(_objects(BEFORE, "StoredConversation").values_list("thread_id", "updated_at"))
    _migrate(AFTER)

    _migrate(BEFORE)

    assert _columns(BEFORE) == THREADS
    rows = _objects(BEFORE, "StoredConversation")
    assert dict(rows.values_list("thread_id", "updated_at")) == touched


@pytest.mark.usefixtures("threads")
def test_a_copy_that_stopped_partway_can_be_run_again() -> None:
    _migrate(CREATED)
    plain = _objects(CREATED, "StoredConversation").get(thread_id="plain")
    _objects(CREATED, "StoredMessage").create(
        conversation_id=plain.pk, position=0, body={"id": "stale"}, digest="stale"
    )

    _migrate(COPIED)

    rows = _objects(COPIED, "StoredMessage").filter(conversation_id=plain.pk).order_by("position")
    assert list(rows.values_list("body", flat=True)) == THREADS["plain"]


@pytest.mark.usefixtures("threads")
def test_a_column_that_holds_no_list_stops_the_copy_before_anything_is_dropped() -> None:
    broken = _objects(BEFORE, "StoredConversation").create(
        owner_id="7", thread_id="broken", messages={"not": "a list"}
    )

    with pytest.raises(ValueError, match=f"^StoredConversation {broken.pk} holds dict"):
        _migrate(AFTER)

    assert _columns(CREATED) == {**THREADS, "broken": {"not": "a list"}}
    broken.delete()


@pytest.mark.usefixtures("threads")
@pytest.mark.parametrize("thread_id", list(THREADS))
def test_the_first_save_after_the_copy_writes_only_the_message_it_appends(thread_id: str) -> None:
    _migrate(AFTER)
    messages = [*THREADS[thread_id], {"id": "new", "content": "appended"}]

    with CaptureQueriesContext(connection) as queries:
        DefaultConversationStore()._store(Conversation(thread_id, messages), "7")

    touching = [q["sql"] for q in queries.captured_queries if "storedmessage" in q["sql"]]
    assert [sql.split()[0] for sql in touching] == ["SELECT", "INSERT"]
    rows = _objects(AFTER, "StoredMessage").filter(conversation__thread_id=thread_id)
    assert rows.count() == len(messages)
