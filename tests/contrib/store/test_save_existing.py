from __future__ import annotations

import threading
from collections.abc import Callable, Iterator
from dataclasses import replace
from typing import Any

import pytest
from django.db import connection
from django.test import override_settings

from django_spec_agents.contrib.store import default_conversation_store
from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.contrib.store.models import StoredConversation, StoredMessage
from django_spec_agents.persistence.types.conversation import Conversation
from django_spec_agents.persistence.types.thread_ref import ThreadRef
from tests.contrib.store.reads_elsewhere import ReadsElsewhere

pytestmark = pytest.mark.django_db

_ON_POSTGRESQL = pytest.mark.skipif(
    connection.vendor != "postgresql", reason="SQLite serialises its writers"
)


def _thread(*names: str) -> Conversation:
    return Conversation("t1", [{"id": name, "role": "user", "content": name} for name in names])


def _read(owner_id: str = "7") -> Conversation:
    found = DefaultConversationStore()._fetch("t1", owner_id)
    assert found is not None
    return found


def _names() -> list[str]:
    return [message["id"] for message in _read().messages]


def _saved_at() -> Any:
    return StoredConversation.objects.values_list("updated_at", flat=True).get()


@pytest.mark.parametrize("with_read", [False, True])
def test_a_save_after_a_delete_writes_nothing_and_says_so(with_read: bool) -> None:
    store = DefaultConversationStore()
    store._store(_thread("m1"), "7")
    read = _read() if with_read else None
    store._remove("t1", "7")

    assert store._store_existing(_thread("m1", "m2"), "7", read) is False

    assert not StoredConversation.objects.exists()
    assert not StoredMessage.objects.exists()


def test_a_thread_that_exists_is_saved_whatever_it_holds() -> None:
    store = DefaultConversationStore()
    store._store(_thread("m1"), "7")
    store._store(_thread("m1", "theirs"), "7")
    before = _saved_at()

    assert store._store_existing(_thread("m1", "ours"), "7", None) is True

    assert _names() == ["m1", "ours"]
    assert _saved_at() > before


@pytest.mark.parametrize(
    "theirs",
    [["m1", "theirs"], ["theirs"], []],
    ids=["one more message", "another message", "no message"],
)
def test_a_save_after_another_save_writes_nothing_and_says_so(theirs: list[str]) -> None:
    store = DefaultConversationStore()
    store._store(_thread("m1"), "7")
    read = _read()
    store._store(_thread(*theirs), "7")
    before = _saved_at()

    assert store._store_existing(_thread("m1", "ours"), "7", read) is False

    assert _names() == theirs
    assert _saved_at() == before


def test_an_unchanged_thread_is_saved_and_the_read_is_then_out_of_date() -> None:
    store = DefaultConversationStore()
    store._store(_thread("m1"), "7")
    read = _read()

    assert store._store_existing(_thread("m1", "first"), "7", read) is True
    assert store._store_existing(_thread("m1", "second"), "7", read) is False

    assert _names() == ["m1", "first"]


def test_a_save_without_the_link_leaves_an_unlinked_thread_unlinked() -> None:
    """The example on the storage page: a link read before the unlink would put it back."""
    store = DefaultConversationStore()
    store._store(replace(_thread("m1"), parent=ThreadRef("parent")), "7")
    read = _read()
    assert read.parent is not None
    store._unlink_parent("t1", "7")
    added = _thread("m1", "ours").messages
    changed = replace(read, messages=added, parent=None, lineage=None)

    assert store._store_existing(changed, "7", read) is True

    assert _names() == ["m1", "ours"]
    assert _read().parent is None


def test_a_rename_and_a_save_of_the_same_messages_are_no_change() -> None:
    store = DefaultConversationStore()
    store._store(_thread("m1"), "7")
    read = _read()
    store._rename("t1", "Renamed", "7")
    store._store(_thread("m1"), "7")

    assert store._store_existing(_thread("m1", "m2"), "7", read) is True

    (meta,) = store._list("7", None)
    assert (meta.title, _names()) == ("Renamed", ["m1", "m2"])


@pytest.mark.parametrize("value", [{2: "a", 10: "b"}, 1e16], ids=["integer keys", "a large float"])
def test_a_message_the_database_spells_another_way_is_unchanged(value: object) -> None:
    store = DefaultConversationStore()
    store._store(Conversation("t1", [{"id": "m1", "value": value}]), "7")

    assert store._store_existing(_thread("m2"), "7", _read()) is True


def test_another_owners_thread_and_another_scopes_are_not_there_to_save() -> None:
    DefaultConversationStore()._store(_thread("m1"), "7")

    assert DefaultConversationStore()._store_existing(_thread("x"), "8", None) is False
    assert DefaultConversationStore(scope="a")._store_existing(_thread("x"), "7", None) is False

    assert StoredConversation.objects.count() == 1
    assert _names() == ["m1"]


def test_the_thread_is_compared_in_the_database_it_is_written_to() -> None:
    store = DefaultConversationStore()
    store._store(_thread("m1"), "7")
    read = _read()

    with override_settings(DATABASE_ROUTERS=[ReadsElsewhere()]):
        assert store._store_existing(_thread("m1", "m2"), "7", read) is True


@pytest.fixture
def held(monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[threading.Event, threading.Event]]:
    """The first save to write its messages stops before it commits, until the second event."""
    reached, resume = threading.Event(), threading.Event()
    write: Callable[..., None] = default_conversation_store._write_messages

    def holding(*args: Any) -> None:
        write(*args)
        if threading.current_thread().name == "first":
            reached.set()
            assert resume.wait(timeout=10)

    monkeypatch.setattr(default_conversation_store, "_write_messages", holding)
    yield reached, resume
    resume.set()


def _race(
    held: tuple[threading.Event, threading.Event],
    first: Callable[[], object],
    second: Callable[[], object],
) -> tuple[bool, dict[str, object]]:
    """Whether ``second`` waited for ``first`` to commit, and what each answered."""
    reached, resume = held
    answers: dict[str, object] = {}

    def run(act: Callable[[], object]) -> None:
        try:
            answers[threading.current_thread().name] = act()
        except BaseException as error:
            answers[threading.current_thread().name] = error
        finally:
            connection.close()

    one = threading.Thread(target=run, args=(first,), name="first")
    two = threading.Thread(target=run, args=(second,), name="second")
    one.start()
    assert reached.wait(timeout=10)
    two.start()
    two.join(timeout=0.5)
    waited = two.is_alive()
    resume.set()
    one.join()
    two.join()
    return waited, answers


@_ON_POSTGRESQL
@pytest.mark.django_db(transaction=True)
def test_of_two_writes_at_once_one_wins_and_the_other_is_told(
    held: tuple[threading.Event, threading.Event],
) -> None:
    store = DefaultConversationStore()
    store._store(_thread("m1"), "7")
    read = _read()

    waited, answers = _race(
        held,
        lambda: store._store_existing(_thread("m1", "first"), "7", read),
        lambda: store._store_existing(_thread("m1", "second"), "7", read),
    )

    assert (waited, answers) == (True, {"first": True, "second": False})
    assert _names() == ["m1", "first"]


@_ON_POSTGRESQL
@pytest.mark.django_db(transaction=True)
def test_a_write_that_waited_for_an_ordinary_save_is_told(
    held: tuple[threading.Event, threading.Event],
) -> None:
    store = DefaultConversationStore()
    store._store(_thread("m1"), "7")
    read = _read()

    waited, answers = _race(
        held,
        lambda: store._store(_thread("m1", "first"), "7"),
        lambda: store._store_existing(_thread("m1", "second"), "7", read),
    )

    assert (waited, answers) == (True, {"first": None, "second": False})
    assert _names() == ["m1", "first"]


@_ON_POSTGRESQL
@pytest.mark.django_db(transaction=True)
def test_a_delete_that_waited_for_the_write_removes_the_thread(
    held: tuple[threading.Event, threading.Event],
) -> None:
    store = DefaultConversationStore()
    store._store(_thread("m1"), "7")

    waited, answers = _race(
        held,
        lambda: store._store_existing(_thread("m1", "first"), "7", None),
        lambda: store._remove("t1", "7"),
    )

    assert (waited, answers) == (True, {"first": True, "second": None})
    assert not StoredConversation.objects.exists()


@_ON_POSTGRESQL
@pytest.mark.django_db(transaction=True)
def test_a_write_that_waited_for_a_delete_does_not_bring_the_thread_back() -> None:
    reached, resume = threading.Event(), threading.Event()

    class Held(DefaultConversationStore):
        def conversation_deleted(self, thread_id: str, owner_id: str | None) -> None:
            reached.set()
            assert resume.wait(timeout=10)

    store = Held()
    store._store(_thread("m1"), "7")

    waited, answers = _race(
        (reached, resume),
        lambda: store._remove("t1", "7"),
        lambda: store._store_existing(_thread("m1", "second"), "7", None),
    )

    assert (waited, answers) == (True, {"first": None, "second": False})
    assert not StoredConversation.objects.exists()
