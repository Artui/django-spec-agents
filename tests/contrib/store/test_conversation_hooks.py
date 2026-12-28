from __future__ import annotations

import dataclasses
from collections.abc import Callable
from datetime import timedelta
from typing import Any

import pytest
from asgiref.sync import async_to_sync
from django.core.files.storage import default_storage
from django.db import transaction
from django.test import override_settings

from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.contrib.store.models import (
    StoredAttachment,
    StoredConversation,
    StoredMessage,
    StoredThreadRun,
)
from django_spec_agents.persistence.scoped_conversation_store import ScopedConversationStore
from django_spec_agents.persistence.types.child_lineage_record import ChildLineageRecord
from django_spec_agents.persistence.types.conversation import Conversation
from django_spec_agents.persistence.types.run_outcome import RunOutcome
from django_spec_agents.persistence.types.run_waiting import RunWaiting
from django_spec_agents.persistence.types.thread_ref import ThreadRef
from django_spec_agents.persistence.types.thread_run_status import ThreadRunStatus
from tests.contrib.store.rows import stored_attachment
from tests.request_helpers import authed_request

pytestmark = pytest.mark.django_db

_PARENT = ThreadRef("p1", "a")
_LINEAGE = ChildLineageRecord(root=_PARENT, depth=1, tools=["search"])
_CHAINED = dataclasses.replace(_LINEAGE, chain=[["agent", "bot"], ["user", "7"]])


class _RecordingStore(DefaultConversationStore):
    """Records each hook call, with what the database held for the thread at that moment."""

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.deleted: list[tuple[Any, ...]] = []
        self.unlinked: list[tuple[Any, ...]] = []

    def conversation_deleted(self, thread_id: str, owner_id: str | None) -> None:
        self.deleted.append((thread_id, owner_id, self._exists(thread_id, owner_id)))

    def conversation_unlinked(
        self, thread_id: str, owner_id: str | None, parent: ThreadRef | None
    ) -> None:
        self.unlinked.append((thread_id, owner_id, parent, _links()))


class _RefusingStore(DefaultConversationStore):
    """Refuses both changes, as a hook whose own write failed does."""

    def conversation_deleted(self, thread_id: str, owner_id: str | None) -> None:
        raise RuntimeError("the host's write failed")

    def conversation_unlinked(
        self, thread_id: str, owner_id: str | None, parent: ThreadRef | None
    ) -> None:
        raise RuntimeError("the host's write failed")


class _ReadsElsewhere:
    """Routes reads to an alias that does not exist, so a read that follows it fails."""

    def db_for_read(self, model: Any, **hints: Any) -> str:
        return "replica"

    def db_for_write(self, model: Any, **hints: Any) -> str:
        return "default"


class _Routed:
    """Routes every read and write to ``routed``."""

    def db_for_read(self, model: Any, **hints: Any) -> str:
        return "routed"

    def db_for_write(self, model: Any, **hints: Any) -> str:
        return "routed"


def _save(thread_id: str = "t1", *attachment_ids: str, **fields: Any) -> None:
    message = {
        "id": "u1",
        "role": "user",
        "content": "look",
        "attachments": [{"id": attachment_id} for attachment_id in attachment_ids],
    }
    conversation = Conversation(thread_id=thread_id, messages=[message], **fields)
    DefaultConversationStore()._store(conversation, "7")


def _links() -> list[tuple[Any, ...]]:
    return list(StoredConversation.objects.values_list("parent_thread_id", "parent_scope"))


def _kept(row: StoredAttachment) -> bool:
    """Whether the attachment is still there, its row and its file alike."""
    exists = StoredAttachment.objects.filter(pk=row.pk).exists()
    assert exists is default_storage.exists(row.file.name)
    return exists


@pytest.fixture
def commits(django_capture_on_commit_callbacks: Callable[..., Any]) -> Callable[..., Any]:
    return lambda: django_capture_on_commit_callbacks(execute=True)


# -- conversation_deleted ------------------------------------------------------


def test_deleting_a_thread_calls_the_hook_once_after_its_row_is_gone() -> None:
    _save("t1")
    _save("t2")
    store = _RecordingStore()

    store._remove("t1", "7")

    assert store.deleted == [("t1", "7", False)]


def test_deleting_a_missing_thread_calls_no_hook() -> None:
    _save("t1")
    store = _RecordingStore()

    store._remove("t1", "8")
    store._remove("absent", "7")

    assert store.deleted == []


def test_deleting_a_thread_twice_calls_the_hook_once() -> None:
    _save("t1")
    store = _RecordingStore()

    store._remove("t1", "7")
    store._remove("t1", "7")

    assert len(store.deleted) == 1


@pytest.mark.django_db(transaction=True)
def test_a_hook_that_raises_undoes_the_delete_and_keeps_the_files() -> None:
    row = stored_attachment("a1")
    _save("t1", "a1")

    with pytest.raises(RuntimeError, match="the host's write failed"):
        async_to_sync(_RefusingStore().delete)("t1", request=authed_request())

    assert StoredMessage.objects.filter(conversation__thread_id="t1").count() == 1
    assert _kept(row)
    assert StoredConversation.objects.get().attachments.get() == row


@pytest.mark.django_db(transaction=True)
def test_the_hook_writes_in_the_transaction_of_the_delete() -> None:
    _save("t1")
    _save("child")

    class Refusing(DefaultConversationStore):
        def conversation_deleted(self, thread_id: str, owner_id: str | None) -> None:
            StoredConversation.objects.filter(thread_id="child").update(title="written")
            raise RuntimeError

    with pytest.raises(RuntimeError):
        Refusing()._remove("t1", "7")

    assert not StoredConversation.objects.filter(title="written").exists()


@pytest.mark.django_db(transaction=True)
def test_a_delete_of_its_own_removes_the_files_once_it_returns() -> None:
    row = stored_attachment("a1")
    _save("t1", "a1")

    DefaultConversationStore()._remove("t1", "7")

    assert not _kept(row)


@pytest.mark.django_db(transaction=True)
def test_a_delete_the_callers_transaction_undoes_keeps_the_files() -> None:
    row = stored_attachment("a1")
    _save("t1", "a1")

    with pytest.raises(RuntimeError), transaction.atomic():
        DefaultConversationStore()._remove("t1", "7")
        raise RuntimeError

    assert StoredConversation.objects.filter(thread_id="t1").exists()
    assert _kept(row)


@pytest.mark.django_db(transaction=True)
def test_a_delete_in_the_callers_transaction_removes_the_files_at_its_commit() -> None:
    row = stored_attachment("a1")
    _save("t1", "a1")

    with transaction.atomic():
        DefaultConversationStore()._remove("t1", "7")
        assert _kept(row)

    assert not _kept(row)


def test_a_hook_can_delete_the_threads_children(commits: Callable[..., Any]) -> None:
    row = stored_attachment("a1")
    _save("t1")
    _save("child", "a1", parent=ThreadRef("t1"))
    seen: list[str] = []

    class Cascading(DefaultConversationStore):
        def conversation_deleted(self, thread_id: str, owner_id: str | None) -> None:
            seen.append(thread_id)
            children = StoredConversation.objects.filter(parent_thread_id=thread_id)
            for child in list(children.values_list("thread_id", flat=True)):
                self._remove(child, owner_id)

    with commits():
        Cascading()._remove("t1", "7")

    assert seen == ["t1", "child"]
    assert not StoredConversation.objects.exists()
    assert not _kept(row)


# -- conversation_unlinked -----------------------------------------------------


def test_unlinking_a_thread_calls_the_hook_once_with_the_parent_it_had() -> None:
    _save("t1", parent=_PARENT, lineage=_LINEAGE)
    store = _RecordingStore()

    store._unlink_parent("t1", "7")
    store._unlink_parent("t1", "7")

    assert store.unlinked == [("t1", "7", _PARENT, [(None, None)])]


def test_unlinking_a_missing_thread_calls_no_hook() -> None:
    _save("t1", parent=_PARENT)
    store = _RecordingStore()

    store._unlink_parent("t1", "8")
    store._unlink_parent("absent", "7")

    assert store.unlinked == []


def test_unlinking_a_thread_with_no_parent_calls_no_hook() -> None:
    _save("t1")
    store = _RecordingStore()

    store._unlink_parent("t1", "7")

    assert store.unlinked == []


def test_unlinking_a_thread_with_a_chain_calls_the_hook_and_keeps_its_lineage() -> None:
    _save("t1", parent=_PARENT, lineage=_CHAINED)
    store = _RecordingStore()

    store._unlink_parent("t1", "7")
    store._unlink_parent("t1", "7")

    assert [parent for _, _, parent, _ in store.unlinked] == [_PARENT]
    assert StoredConversation.objects.get().lineage == _CHAINED.to_json()


def test_a_thread_that_has_only_a_lineage_is_unlinked_from_no_parent() -> None:
    _save("t1", lineage=_LINEAGE)
    store = _RecordingStore()

    store._unlink_parent("t1", "7")

    assert [parent for _, _, parent, _ in store.unlinked] == [None]
    assert StoredConversation.objects.filter(lineage__isnull=True).exists()


@pytest.mark.django_db(transaction=True)
def test_a_hook_that_raises_undoes_the_unlink() -> None:
    _save("t1", parent=_PARENT, lineage=_LINEAGE)
    store: Any = _RefusingStore()

    with pytest.raises(RuntimeError, match="the host's write failed"):
        async_to_sync(store.unlink_parent)("t1", request=authed_request())

    fetched = DefaultConversationStore()._fetch("t1", "7")
    assert fetched is not None
    assert (fetched.parent, fetched.lineage) == (_PARENT, _LINEAGE)


# -- Both ----------------------------------------------------------------------


@pytest.mark.django_db(transaction=True)
def test_the_public_methods_reach_the_hooks_with_the_resolved_owner() -> None:
    _save("a:t1", parent=_PARENT)
    inner = _RecordingStore()
    store: Any = ScopedConversationStore(inner, scope="a")

    async_to_sync(store.unlink_parent)("t1", request=authed_request())
    async_to_sync(store.delete)("t1", request=authed_request())

    assert [call[:3] for call in inner.unlinked] == [("a:t1", "7", _PARENT)]
    assert inner.deleted == [("a:t1", "7", False)]


def test_a_store_that_reads_from_a_replica_decides_on_the_database_it_writes() -> None:
    _save("t1", "a1", parent=_PARENT)
    runs, request = DefaultRunStore(), authed_request()
    runs._claim("t1", "r1", request, timedelta(minutes=5), None)
    held = RunWaiting(kind="approval", summary="delete_thing", tool_call_id="c1", destructive=True)
    runs._finish("t1", "r1", RunOutcome.WAITING, (held,), request)
    calls: list[str] = []

    class Counting(DefaultConversationStore):
        def conversation_deleted(self, thread_id: str, owner_id: str | None) -> None:
            calls.append("deleted")

        def conversation_unlinked(
            self, thread_id: str, owner_id: str | None, parent: ThreadRef | None
        ) -> None:
            calls.append("unlinked")

    with override_settings(DATABASE_ROUTERS=[_ReadsElsewhere()]):
        Counting()._unlink_parent("t1", "7")
        Counting()._remove("t1", "7")

    assert calls == ["unlinked", "deleted"]
    assert StoredThreadRun.objects.get().status == ThreadRunStatus.IDLE


@pytest.mark.django_db(transaction=True, databases=["default", "routed"])
def test_a_delete_on_a_routed_database_keeps_the_files_until_it_commits() -> None:
    row = stored_attachment("a1")
    _save("t1", "a1")

    with override_settings(DATABASE_ROUTERS=[_Routed()]):
        with pytest.raises(RuntimeError), transaction.atomic(using="routed"):
            DefaultConversationStore()._remove("t1", "7")
            raise RuntimeError("the outer transaction failed")
        assert _kept(row)

        DefaultConversationStore()._remove("t1", "7")

    assert not _kept(row)


@pytest.mark.django_db(transaction=True)
def test_the_files_of_a_deleted_thread_are_judged_on_the_database_it_writes() -> None:
    row, shared = stored_attachment("a1"), stored_attachment("a2")
    _save("t1", "a1", "a2")
    _save("t2", "a2")

    with override_settings(DATABASE_ROUTERS=[_ReadsElsewhere()]):
        DefaultConversationStore()._remove("t1", "7")

    assert (_kept(row), _kept(shared)) == (False, True)
