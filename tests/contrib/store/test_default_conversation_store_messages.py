from __future__ import annotations

import threading
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from django.core.files.base import ContentFile
from django.db import connection
from django.db.models import QuerySet
from django.db.models.signals import post_delete
from django.test import override_settings
from django.test.utils import CaptureQueriesContext

from django_spec_agents.contrib.store import default_conversation_store
from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.contrib.store.models import (
    StoredAttachment,
    StoredConversation,
    StoredMessage,
)
from django_spec_agents.persistence.types.conversation import Conversation
from django_spec_agents.persistence.types.thread_ref import ThreadRef
from tests.contrib.store.reads_elsewhere import ReadsElsewhere

TABLE = "django_spec_agents_store_storedmessage"

pytestmark = pytest.mark.django_db


def _message(name: str) -> dict[str, Any]:
    return {"id": name, "role": "user", "content": f"body of {name}"}


def _messages(*names: str) -> list[Any]:
    return [_message(name) for name in names]


def _save(messages: list[Any], **fields: Any) -> list[str]:
    """Save the thread, and return the statements it ran."""
    with CaptureQueriesContext(connection) as queries:
        DefaultConversationStore()._store(Conversation("t1", messages, **fields), "7")
    return [query["sql"] for query in queries.captured_queries]


def _verbs(ran: list[str]) -> list[str]:
    """Each statement's verb, the transaction's own left out."""
    verbs = [sql.split()[0] for sql in ran]
    return [verb for verb in verbs if verb not in ("BEGIN", "SAVEPOINT", "RELEASE")]


def _stored() -> list[Any]:
    fetched = DefaultConversationStore()._fetch("t1", "7")
    assert fetched is not None
    return fetched.messages


def _rows() -> dict[str, int]:
    """Each stored message's row id, by the message's own id."""
    with connection.cursor() as cursor:
        cursor.execute(f"SELECT id, position FROM {TABLE} ORDER BY position")  # noqa: S608
        found = cursor.fetchall()
    return {message["id"]: pk for message, (pk, _) in zip(_stored(), found, strict=True)}


def _kept(before: dict[str, int]) -> list[str]:
    """The messages whose row is the one they had ``before``."""
    after = _rows()
    return [name for name, pk in before.items() if after.get(name) == pk]


def test_appending_one_message_writes_that_message_alone() -> None:
    _save(_messages("m1", "m2"))

    ran = _save(_messages("m1", "m2", "m3"))

    written = [sql for sql in ran if not sql.startswith("SELECT")]
    assert any("body of m3" in sql for sql in written)
    assert not any("body of m1" in sql or "body of m2" in sql for sql in written)
    touching = [sql for sql in ran if TABLE in sql]
    assert [sql.split()[0] for sql in touching] == ["SELECT", "INSERT"]
    assert _stored() == _messages("m1", "m2", "m3")


def test_no_save_selects_a_message_body() -> None:
    _save(_messages("m1", "m2"))

    # A project's delete signal makes Django read the rows it deletes.
    def listener(**kwargs: Any) -> None: ...

    post_delete.connect(listener)
    try:
        ran = [*_save(_messages("m1", "m3")), *_save(_messages("m1")), *_save(_messages("m4"))]
    finally:
        post_delete.disconnect(listener)

    selects = [sql for sql in ran if sql.startswith("SELECT")]
    assert not any('"body"' in sql or '"messages"' in sql for sql in selects)
    assert any("digest" in sql for sql in selects)
    assert _stored() == _messages("m4")


@pytest.mark.parametrize(
    ("before", "after", "kept"),
    [
        pytest.param("u1 a1", "u1 a1 u2 a2", "u1 a1", id="a run appends"),
        pytest.param("u1 G a1", "u1 a1 G u2 a2", "u1", id="the guides record moves"),
        pytest.param("u1 a1 R", "u1 a1 S", "u1 a1", id="the trailing record is replaced"),
        pytest.param("u1 a1 u2 a2 u3", "u1 a1 u2 b2", "u1 a1 u2", id="a prompt is resubmitted"),
        pytest.param("u1 a1 u2 a2", "u1 a1", "u1 a1", id="the tail is cut"),
        pytest.param("u1 a1", "", "", id="the thread is emptied"),
        pytest.param("", "u1", "", id="an empty thread gains its first message"),
        pytest.param("u1 a1 u2", "u1 b1 u2", "u1", id="a middle message changes"),
    ],
)
def test_a_save_rewrites_from_the_first_message_that_differs(
    before: str, after: str, kept: str
) -> None:
    _save(_messages(*before.split()))
    rows = _rows()

    _save(_messages(*after.split()))

    assert _stored() == _messages(*after.split())
    assert _kept(rows) == kept.split()


def test_an_unchanged_thread_gains_a_parent_without_writing_a_message() -> None:
    _save(_messages("m1", "m2"))

    ran = _save(_messages("m1", "m2"), parent=ThreadRef("p1", "board"), routine_id="r1")

    assert [sql.split()[0] for sql in ran if TABLE in sql] == ["SELECT"]
    fetched = DefaultConversationStore()._fetch("t1", "7")
    assert fetched is not None
    assert (fetched.parent, fetched.routine_id) == (ThreadRef("p1", "board"), "r1")


def test_a_message_whose_keys_come_in_another_order_is_unchanged() -> None:
    _save(_messages("m1"))

    ran = _save([dict(reversed(_message("m1").items()))])

    assert [sql.split()[0] for sql in ran if TABLE in sql] == ["SELECT"]


def test_a_message_with_keys_of_two_types_is_saved_as_json_keeps_it() -> None:
    _save([{"n": {"a": 1, 2: "b"}}])

    ran = _save([{"n": {"a": 1, 2: "b"}}])

    assert _stored() == [{"n": {"a": 1, "2": "b"}}]
    assert [sql.split()[0] for sql in ran if TABLE in sql] == ["SELECT"]


def test_messages_load_in_position_order() -> None:
    row = StoredConversation.objects.create(owner_id="7", thread_id="t1")
    for position in (2, 0, 1):
        StoredMessage.objects.create(conversation=row, position=position, body=position)

    assert _stored() == [0, 1, 2]


def test_a_save_compares_with_the_database_it_writes_to() -> None:
    _save(_messages("m1", "m2"))

    with override_settings(DATABASE_ROUTERS=[ReadsElsewhere()]):
        _save(_messages("m1", "m3"))

    assert _stored() == _messages("m1", "m3")


def test_a_save_updates_the_conversation_once() -> None:
    first, later = _save(_messages("m1")), _save(_messages("m1", "m2"))

    for ran, verbs in ((first, ["UPDATE", "SELECT", "INSERT"]), (later, ["UPDATE", "SELECT"])):
        touching = [
            sql.split()[0] for sql in ran if '_storedconversation"' in sql.split("WHERE")[0]
        ]
        assert touching == verbs


def test_only_the_save_that_brings_a_title_runs_a_query_for_it() -> None:
    _save([])

    untitled, titling, titled = _save([]), _save(_messages("m1")), _save(_messages("m1"))

    assert _verbs(untitled) == _verbs(titled) == ["UPDATE", "SELECT", "SELECT", "SELECT"]
    assert _verbs(titling) == ["UPDATE", "SELECT", "UPDATE", "SELECT", "INSERT", "SELECT"]


def test_a_rename_after_a_save_read_the_title_is_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    _save([])
    get_or_create = QuerySet.get_or_create

    def renamed_after(rows: QuerySet[Any], **kwargs: Any) -> Any:
        monkeypatch.undo()
        found = get_or_create(rows, **kwargs)
        DefaultConversationStore()._rename("t1", "Trip planning", "7")
        return found

    monkeypatch.setattr(QuerySet, "get_or_create", renamed_after)

    _save(_messages("m1"))

    (meta,) = DefaultConversationStore()._list("7", None)
    assert meta.title == "Trip planning"


def test_a_message_that_is_null_or_no_object_round_trips() -> None:
    messages = [None, "text", 7, {"content": "żółć", "n": [1.5, {}]}]

    _save(messages)

    assert _stored() == messages


def test_a_save_opens_its_transaction_with_a_write() -> None:
    _save(_messages("m1"))

    ran = [
        sql for sql in _save(_messages("m1", "m2")) if not sql.startswith(("SAVEPOINT", "BEGIN"))
    ]

    assert ran[0].startswith("UPDATE")


def test_a_first_save_that_loses_the_race_still_leaves_its_own_transcript(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    get_or_create = QuerySet.get_or_create

    def beaten(rows: QuerySet[Any], **kwargs: Any) -> Any:
        monkeypatch.undo()
        DefaultConversationStore()._store(Conversation("t1", _messages("theirs", "more")), "7")
        return get_or_create(rows, **kwargs)

    monkeypatch.setattr(QuerySet, "get_or_create", beaten)

    _save(_messages("ours"))

    assert _stored() == _messages("ours")
    (meta,) = DefaultConversationStore()._list("7", None)
    assert (meta.title, meta.preview) == ("body of theirs", "body of ours")


@pytest.mark.parametrize(
    ("renamed", "title"), [(None, "body of ours"), ("Trip planning", "Trip planning")]
)
def test_a_first_save_beaten_by_a_link_titles_it_unless_renamed(
    renamed: str | None, title: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    get_or_create = QuerySet.get_or_create

    def beaten(rows: QuerySet[Any], **kwargs: Any) -> Any:
        monkeypatch.undo()
        DefaultConversationStore()._store(Conversation("t1", []), "7")
        if renamed is not None:
            DefaultConversationStore()._rename("t1", renamed, "7")
        return get_or_create(rows, **kwargs)

    monkeypatch.setattr(QuerySet, "get_or_create", beaten)

    _save(_messages("ours"))

    (meta,) = DefaultConversationStore()._list("7", None)
    assert meta.title == title


@pytest.fixture
def paused(monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[threading.Event, threading.Event]]:
    """The first save to write its rows stops before it commits, until the second event is set."""
    reached, resume = threading.Event(), threading.Event()
    write: Callable[..., None] = default_conversation_store._write_messages

    def pausing(*args: Any) -> None:
        write(*args)
        if not reached.is_set():
            reached.set()
            assert resume.wait(timeout=10)

    monkeypatch.setattr(default_conversation_store, "_write_messages", pausing)
    yield reached, resume
    resume.set()


@pytest.mark.skipif(connection.vendor != "postgresql", reason="SQLite serialises its writers")
@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("existing", [["m1", "m2"], None], ids=["a stored thread", "a first save"])
def test_two_saves_at_once_leave_the_last_ones_transcript_whole(
    paused: tuple[threading.Event, threading.Event], existing: list[str] | None
) -> None:
    reached, resume = paused
    if existing is not None:
        resume.set()
        _save(_messages(*existing))
        reached.clear()
        resume.clear()
    failures: list[BaseException] = []

    def save(names: list[str]) -> None:
        try:
            DefaultConversationStore()._store(Conversation("t1", _messages(*names)), "7")
        except BaseException as error:
            failures.append(error)
        finally:
            connection.close()

    first = threading.Thread(target=save, args=(["m1", "a", "b", "c", "d"],))
    second = threading.Thread(target=save, args=(["m1", "m2", "x"],))
    first.start()
    assert reached.wait(timeout=10)
    second.start()
    second.join(timeout=0.5)
    waited = second.is_alive()
    resume.set()
    first.join()
    second.join()

    assert (waited, failures) == (True, [])
    assert _stored() == _messages("m1", "m2", "x")


@pytest.mark.skipif(connection.vendor != "postgresql", reason="SQLite serialises its writers")
@pytest.mark.django_db(transaction=True)
def test_a_delete_during_a_save_waits_and_removes_the_thread(
    paused: tuple[threading.Event, threading.Event],
) -> None:
    reached, resume = paused
    resume.set()
    _save(_messages("m1"))
    reached.clear()
    resume.clear()
    failures: list[BaseException] = []

    def run(act: Callable[[], None]) -> None:
        try:
            act()
        except BaseException as error:
            failures.append(error)
        finally:
            connection.close()

    store = DefaultConversationStore()
    quoting = {**_message("m2"), "attachments": [{"id": "a1"}]}
    saved = Conversation("t1", [_message("m1"), quoting])
    StoredAttachment.objects.create(owner_id="7", attachment_id="a1", file=ContentFile(b"x", "a1"))
    save = threading.Thread(target=run, args=(lambda: store._store(saved, "7"),))
    remove = threading.Thread(target=run, args=(lambda: store._remove("t1", "7"),))
    save.start()
    assert reached.wait(timeout=10)
    remove.start()
    remove.join(timeout=0.5)
    waited = remove.is_alive()
    resume.set()
    save.join()
    remove.join()

    assert (waited, failures) == (True, [])
    assert store._fetch("t1", "7") is None
    assert not StoredMessage.objects.exists()
    assert not StoredAttachment.objects.exists()
