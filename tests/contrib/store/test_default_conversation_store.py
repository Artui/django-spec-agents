from __future__ import annotations

import dataclasses
from collections.abc import Callable
from typing import Any

import pytest
from asgiref.sync import async_to_sync
from django.contrib.sessions.backends.cache import SessionStore
from django.core.files.storage import default_storage
from django.db import connection

from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.contrib.store.models import StoredAttachment, StoredConversation
from django_spec_agents.persistence.anonymous_operation_error import AnonymousOperationError
from django_spec_agents.persistence.identifier_too_long_error import IdentifierTooLongError
from django_spec_agents.persistence.scoped_conversation_store import ScopedConversationStore
from django_spec_agents.persistence.types.child_lineage_record import ChildLineageRecord
from django_spec_agents.persistence.types.conversation import Conversation
from django_spec_agents.persistence.types.thread_ref import ThreadRef
from tests.contrib.store.rows import at_limit, refusal, stored_attachment, too_long
from tests.request_helpers import anonymous_request, authed_request

pytestmark = pytest.mark.django_db


def _conv(
    thread_id: str = "t1", text: str = "book a flight", owner_id: str | None = "7"
) -> Conversation:
    return Conversation(
        thread_id=thread_id,
        messages=[{"id": "u1", "role": "user", "content": text}],
        owner_id=owner_id,
    )


def _conv_with(
    *attachment_ids: str,
    thread_id: str = "t1",
    owner_id: str | None = "7",
) -> Conversation:
    message: dict[str, Any] = {
        "id": "u1",
        "role": "user",
        "content": "look at this",
        "attachments": [{"id": attachment_id} for attachment_id in attachment_ids],
    }
    return Conversation(thread_id=thread_id, messages=[message], owner_id=owner_id)


def test_store_then_fetch_round_trips() -> None:
    store = DefaultConversationStore()
    store._store(_conv(), "7")
    fetched = store._fetch("t1", "7")
    assert fetched is not None
    assert fetched.thread_id == "t1"
    assert [m["id"] for m in fetched.messages] == ["u1"]
    assert fetched.owner_id == "7"


def test_fetch_missing_returns_none() -> None:
    assert DefaultConversationStore()._fetch("absent", "7") is None


def test_store_denormalizes_title_and_preview() -> None:
    store = DefaultConversationStore()
    store._store(_conv(text="book a flight"), "7")
    (meta,) = store._list("7", None)
    assert meta.thread_id == "t1"
    assert meta.title == "book a flight"
    assert meta.preview == "book a flight"
    assert meta.updated_at is not None
    assert meta.owner_id == "7"


def test_list_is_owner_scoped() -> None:
    store = DefaultConversationStore()
    store._store(_conv("t1"), "7")
    store._store(_conv("t2"), "7")
    store._store(_conv("t3"), "99")  # a different owner
    assert {meta.thread_id for meta in store._list("7", None)} == {"t1", "t2"}


def test_resave_preserves_title_and_refreshes_preview() -> None:
    store = DefaultConversationStore()
    store._store(_conv(text="book a flight"), "7")
    store._store(
        Conversation(
            thread_id="t1",
            messages=[
                {"id": "u1", "role": "user", "content": "book a flight"},
                {"id": "u2", "role": "user", "content": "actually, cancel it"},
            ],
            owner_id="7",
        ),
        "7",
    )
    (meta,) = store._list("7", None)
    assert meta.title == "book a flight"  # title kept once derived
    assert meta.preview == "actually, cancel it"


def test_rename_updates_title() -> None:
    store = DefaultConversationStore()
    store._store(_conv(), "7")
    store._rename("t1", "Trip planning", "7")
    (meta,) = store._list("7", None)
    assert meta.title == "Trip planning"


def _linked(thread_id: str = "t1") -> Conversation:
    """A thread as a transport links it: saved before its run has a message."""
    return Conversation(thread_id=thread_id, parent=ThreadRef("p"), owner_id="7")


def test_a_thread_linked_before_its_run_takes_the_prompt_as_its_title() -> None:
    store = DefaultConversationStore()
    store._store(_linked(), "7")
    assert store._list("7", None)[0].title == "New conversation"

    store._store(_conv(text="check the overdue invoices"), "7")

    assert store._list("7", None)[0].title == "check the overdue invoices"


@pytest.mark.parametrize("first", [_linked(), _conv()], ids=["before a message", "after one"])
def test_a_rename_is_kept_through_later_saves(first: Conversation) -> None:
    store = DefaultConversationStore()
    store._store(first, "7")
    store._rename("t1", "Trip planning", "7")

    for text in ("book a flight", "book a train"):
        store._store(_conv(text=text), "7")

        assert store._list("7", None)[0].title == "Trip planning"


def test_a_rename_to_the_placeholder_is_derived_again() -> None:
    store = DefaultConversationStore()
    store._store(_conv(), "7")
    store._rename("t1", "New conversation", "7")

    store._store(_conv(), "7")

    assert store._list("7", None)[0].title == "book a flight"


def test_a_thread_ending_in_a_tool_result_previews_the_last_thing_said() -> None:
    tool = {"id": "r1", "role": "tool", "toolCallId": "c1", "content": '{"items":[{}]}'}
    asked = _conv()
    asked.messages.append(tool)
    store = DefaultConversationStore()

    store._store(asked, "7")

    assert store._list("7", None)[0].preview == "book a flight"


def test_remove_deletes() -> None:
    store = DefaultConversationStore()
    store._store(_conv(), "7")
    store._remove("t1", "7")
    assert store._fetch("t1", "7") is None


def test_anonymous_owner_normalized_to_empty_string() -> None:
    store = DefaultConversationStore()
    store._store(_conv(owner_id=None), None)
    fetched = store._fetch("t1", None)
    assert fetched is not None
    assert fetched.owner_id is None  # stored "" maps back to None
    assert StoredConversation.objects.get(thread_id="t1").owner_id == ""
    (meta,) = store._list(None, None)
    assert meta.owner_id is None


def test_list_applies_limit() -> None:
    store = DefaultConversationStore()
    for i in range(5):
        store._store(_conv(f"t{i}"), "7")
    assert len(store._list("7", 2)) == 2
    assert len(store._list("7", None)) == 5


def test_exists_is_owner_scoped_and_reads_no_body() -> None:
    store = DefaultConversationStore()
    store._store(_conv("t1"), "7")
    assert store._exists("t1", "7") is True
    assert store._exists("t1", "99") is False  # a different owner
    assert store._exists("absent", "7") is False


def test_store_references_the_attachments_its_messages_quote() -> None:
    store = DefaultConversationStore()
    stored_attachment("a1")
    store._store(_conv_with("a1"), "7")
    row = StoredConversation.objects.get(thread_id="t1")
    assert set(row.attachments.values_list("attachment_id", flat=True)) == {"a1"}


def test_resave_reconciles_references_from_the_new_messages() -> None:
    store = DefaultConversationStore()
    stored_attachment("a1")
    stored_attachment("a2")
    store._store(_conv_with("a1"), "7")
    store._store(_conv_with("a2"), "7")
    row = StoredConversation.objects.get(thread_id="t1")
    assert set(row.attachments.values_list("attachment_id", flat=True)) == {"a2"}


def test_remove_deletes_attachments_nothing_else_references(
    django_capture_on_commit_callbacks: Callable[..., Any],
) -> None:
    store = DefaultConversationStore()
    attachment = stored_attachment("a1")
    stored_name = attachment.file.name
    store._store(_conv_with("a1"), "7")

    with django_capture_on_commit_callbacks(execute=True):
        store._remove("t1", "7")

    assert not StoredAttachment.objects.filter(attachment_id="a1").exists()
    assert not default_storage.exists(stored_name)


def test_remove_keeps_an_attachment_another_thread_references(
    django_capture_on_commit_callbacks: Callable[..., Any],
) -> None:
    store = DefaultConversationStore()
    attachment = stored_attachment("a1")
    store._store(_conv_with("a1", thread_id="t1"), "7")
    store._store(_conv_with("a1", thread_id="t2"), "7")

    with django_capture_on_commit_callbacks(execute=True):
        store._remove("t1", "7")

    assert StoredAttachment.objects.filter(attachment_id="a1").exists()
    assert default_storage.exists(attachment.file.name)


def test_remove_leaves_another_owners_attachments_alone(
    django_capture_on_commit_callbacks: Callable[..., Any],
) -> None:
    store = DefaultConversationStore()
    stored_attachment("a1", owner_id="99")
    store._store(_conv_with("a1", owner_id="7"), "7")

    with django_capture_on_commit_callbacks(execute=True):
        store._remove("t1", "7")

    # The id was never resolvable across owners, so it was never referenced.
    assert StoredAttachment.objects.filter(attachment_id="a1").exists()


# -- Identifier widths ---------------------------------------------------------


@pytest.mark.parametrize("field", ["owner_id", "thread_id"])
def test_store_refuses_an_id_longer_than_its_column_before_writing(field: str) -> None:
    value = too_long(StoredConversation, field)
    conversation = _conv(thread_id=value if field == "thread_id" else "t1")

    with pytest.raises(IdentifierTooLongError, match=refusal(StoredConversation, field)):
        DefaultConversationStore()._store(conversation, value if field == "owner_id" else "7")

    assert not StoredConversation.objects.exists()


def test_store_writes_ids_exactly_as_wide_as_their_columns() -> None:
    owner = at_limit(StoredConversation, "owner_id")
    thread = at_limit(StoredConversation, "thread_id")

    DefaultConversationStore()._store(_conv(thread_id=thread), owner)

    assert StoredConversation.objects.filter(owner_id=owner, thread_id=thread).exists()


def test_reads_with_an_over_long_id_find_nothing() -> None:
    store = DefaultConversationStore()
    store._store(_conv(), "7")
    thread = too_long(StoredConversation, "thread_id")

    assert store._fetch(thread, "7") is None
    assert store._exists(thread, "7") is False
    assert store._list(too_long(StoredConversation, "owner_id"), None) == []
    store._rename(thread, "Renamed", "7")
    store._remove(thread, "7")
    assert StoredConversation.objects.get().title == "book a flight"


def test_check_identifiers_refuses_a_thread_id_past_its_column_without_a_query(
    django_assert_num_queries: Any,
) -> None:
    with (
        django_assert_num_queries(0),
        pytest.raises(IdentifierTooLongError, match=refusal(StoredConversation, "thread_id")),
    ):
        DefaultConversationStore().check_identifiers(
            thread_id=too_long(StoredConversation, "thread_id")
        )


def test_check_identifiers_accepts_a_thread_id_at_its_column_width() -> None:
    DefaultConversationStore().check_identifiers(
        thread_id=at_limit(StoredConversation, "thread_id")
    )


def test_check_identifiers_takes_only_the_ids_the_store_keeps() -> None:
    with pytest.raises(TypeError):
        DefaultConversationStore().check_identifiers(thread_id="t1", **{"run_id": "r1"})


def test_a_parent_round_trips_through_fetch_and_list() -> None:
    store = DefaultConversationStore()
    link = ThreadRef(thread_id="p1", scope="a")

    store._store(dataclasses.replace(_conv(), parent=link), "7")

    fetched = store._fetch("t1", "7")
    assert fetched is not None
    assert fetched.parent == link
    assert [meta.parent for meta in store._list("7", None)] == [link]


def test_an_unscoped_parent_round_trips_with_no_scope() -> None:
    store = DefaultConversationStore()

    store._store(dataclasses.replace(_conv(), parent=ThreadRef("p1")), "7")

    fetched = store._fetch("t1", "7")
    assert fetched is not None
    assert fetched.parent == ThreadRef(thread_id="p1", scope=None)


def test_a_thread_saved_without_a_parent_has_none() -> None:
    store = DefaultConversationStore()
    store._store(_conv(), "7")
    fetched = store._fetch("t1", "7")
    assert fetched is not None
    assert fetched.parent is None
    assert [meta.parent for meta in store._list("7", None)] == [None]


def test_a_later_save_without_a_parent_keeps_the_link() -> None:
    store = DefaultConversationStore()
    link = ThreadRef(thread_id="p1", scope="a")
    store._store(dataclasses.replace(_conv(), parent=link), "7")

    store._store(_conv(text="a browser turn in the child"), "7")

    fetched = store._fetch("t1", "7")
    assert fetched is not None
    assert fetched.parent == link


def test_a_later_save_with_a_parent_replaces_the_link() -> None:
    store = DefaultConversationStore()
    store._store(dataclasses.replace(_conv(), parent=ThreadRef("p1", scope="a")), "7")

    store._store(dataclasses.replace(_conv(), parent=ThreadRef("p2")), "7")

    fetched = store._fetch("t1", "7")
    assert fetched is not None
    assert fetched.parent == ThreadRef(thread_id="p2", scope=None)


_LINEAGE = ChildLineageRecord(ThreadRef("root1", "main"), 2, ["delete", "search"], ["delete"])


def test_a_lineage_is_kept_as_json_and_read_back() -> None:
    store = DefaultConversationStore()

    store._store(dataclasses.replace(_conv(), parent=ThreadRef("p1"), lineage=_LINEAGE), "7")

    assert StoredConversation.objects.get(thread_id="t1").lineage == {
        "root": {"thread_id": "root1", "scope": "main"},
        "depth": 2,
        "tools": ["delete", "search"],
        "gated": ["delete"],
    }
    fetched = store._fetch("t1", "7")
    assert fetched is not None
    assert fetched.lineage == _LINEAGE


def test_a_later_save_without_a_lineage_keeps_it() -> None:
    store = DefaultConversationStore()
    store._store(dataclasses.replace(_conv(), parent=ThreadRef("p1"), lineage=_LINEAGE), "7")

    store._store(_conv(text="a browser turn in the child"), "7")

    fetched = store._fetch("t1", "7")
    assert fetched is not None
    assert fetched.lineage == _LINEAGE


def test_a_thread_saved_without_a_lineage_has_none() -> None:
    store = DefaultConversationStore()
    store._store(_conv(), "7")
    fetched = store._fetch("t1", "7")
    assert fetched is not None
    assert fetched.lineage is None


@pytest.mark.parametrize("field", ["parent_thread_id", "parent_scope"])
def test_an_over_long_parent_is_refused_with_nothing_written(field: str) -> None:
    store = DefaultConversationStore()
    value = too_long(StoredConversation, field)
    link = ThreadRef(
        thread_id=value if field == "parent_thread_id" else "p1",
        scope=value if field == "parent_scope" else "a",
    )

    with pytest.raises(IdentifierTooLongError) as error:
        store._store(dataclasses.replace(_conv(), parent=link), "7")

    assert error.value.field == field
    assert not StoredConversation.objects.exists()


@pytest.mark.django_db(transaction=True)
async def test_unlinking_leaves_the_child_an_ordinary_thread() -> None:
    store = DefaultConversationStore()
    request = authed_request()
    child = dataclasses.replace(_conv(), parent=ThreadRef("p1", "a"), lineage=_LINEAGE)
    await store.save(child, request=request)

    await store.unlink_parent("t1", request=request)

    loaded = await store.load("t1", request=request)
    assert loaded is not None
    assert (loaded.parent, loaded.lineage) == (None, None)
    assert [m["id"] for m in loaded.messages] == ["u1"]
    assert [meta.parent for meta in await store.list(request=request)] == [None]
    row = await StoredConversation.objects.values(
        "parent_thread_id", "parent_scope", "lineage"
    ).aget(thread_id="t1")
    assert row == {"parent_thread_id": None, "parent_scope": None, "lineage": None}


def test_unlinking_another_owners_thread_changes_nothing() -> None:
    store = DefaultConversationStore()
    store._store(dataclasses.replace(_conv(), parent=ThreadRef("p1"), lineage=_LINEAGE), "7")

    store._unlink_parent("t1", "8")

    fetched = store._fetch("t1", "7")
    assert fetched is not None
    assert (fetched.parent, fetched.lineage) == (ThreadRef("p1"), _LINEAGE)


def test_unlinking_a_missing_thread_writes_nothing() -> None:
    store = DefaultConversationStore()

    store._unlink_parent("absent", "7")

    assert not StoredConversation.objects.exists()


def test_unlinking_keeps_the_threads_place_in_the_list() -> None:
    store = DefaultConversationStore()
    store._store(dataclasses.replace(_conv(), parent=ThreadRef("p1")), "7")
    before = StoredConversation.objects.get(thread_id="t1").updated_at

    store._unlink_parent("t1", "7")

    assert StoredConversation.objects.get(thread_id="t1").updated_at == before


def test_a_routine_id_round_trips_through_fetch_and_list() -> None:
    store = DefaultConversationStore()

    store._store(dataclasses.replace(_conv(), routine_id="12"), "7")

    fetched = store._fetch("t1", "7")
    assert fetched is not None
    assert fetched.routine_id == "12"
    assert [meta.routine_id for meta in store._list("7", None)] == ["12"]


def test_a_thread_saved_without_a_routine_has_none() -> None:
    store = DefaultConversationStore()

    store._store(_conv(), "7")

    fetched = store._fetch("t1", "7")
    assert fetched is not None
    assert fetched.routine_id is None
    assert [meta.routine_id for meta in store._list("7", None)] == [None]


def test_a_later_save_without_a_routine_keeps_it() -> None:
    store = DefaultConversationStore()
    store._store(dataclasses.replace(_conv(), routine_id="12"), "7")

    store._store(_conv(text="a browser turn on the routine's thread"), "7")

    fetched = store._fetch("t1", "7")
    assert fetched is not None
    assert fetched.routine_id == "12"


def test_an_over_long_routine_id_is_refused_with_nothing_written() -> None:
    store = DefaultConversationStore()
    value = too_long(StoredConversation, "routine_id")

    with pytest.raises(IdentifierTooLongError) as caught:
        store._store(dataclasses.replace(_conv(), routine_id=value), "7")

    assert caught.value.field == "routine_id"
    assert not StoredConversation.objects.exists()


def _two_mounts() -> tuple[DefaultConversationStore, DefaultConversationStore]:
    alpha, beta = DefaultConversationStore(scope="alpha"), DefaultConversationStore(scope="beta")
    alpha._store(_conv("a1", "alpha's thread"), "7")
    beta._store(_conv("b1", "beta's thread"), "7")
    return alpha, beta


def test_two_scopes_over_one_table_list_disjoint_threads() -> None:
    alpha, beta = _two_mounts()
    DefaultConversationStore()._store(_conv("n1"), "7")

    assert [m.thread_id for m in alpha._list("7", None)] == ["a1"]
    assert [m.thread_id for m in beta._list("7", None)] == ["b1"]
    assert [m.thread_id for m in DefaultConversationStore()._list("7", None)] == ["n1"]


def test_a_scope_neither_fetches_nor_finds_another_scopes_thread() -> None:
    alpha, beta = _two_mounts()

    assert alpha._fetch("b1", "7") is None
    assert not alpha._exists("b1", "7")
    assert DefaultConversationStore()._fetch("a1", "7") is None


def test_a_scope_cannot_rename_delete_or_unlink_another_scopes_thread() -> None:
    alpha, beta = _two_mounts()
    beta._store(dataclasses.replace(_conv("b1"), parent=ThreadRef("p", "beta")), "7")

    alpha._rename("b1", "hijacked", "7")
    alpha._unlink_parent("b1", "7")
    alpha._remove("b1", "7")

    row = StoredConversation.objects.get(thread_id="b1")
    assert (row.scope, row.title, row.parent_thread_id) == ("beta", "beta's thread", "p")


def test_the_same_thread_id_in_two_scopes_is_two_threads() -> None:
    alpha, beta = DefaultConversationStore(scope="alpha"), DefaultConversationStore(scope="beta")
    alpha._store(_conv("t1", "from alpha"), "7")
    beta._store(_conv("t1", "from beta"), "7")
    DefaultConversationStore()._store(_conv("t1", "unscoped"), "7")
    alpha._store(_conv("t1", "alpha again"), "7")

    fetched = {s: s._fetch("t1", "7") for s in (alpha, beta)}
    assert [m["content"] for m in fetched[alpha].messages] == ["alpha again"]
    assert [m["content"] for m in fetched[beta].messages] == ["from beta"]
    assert StoredConversation.objects.filter(thread_id="t1").count() == 3


def test_an_unscoped_store_writes_a_null_scope() -> None:
    DefaultConversationStore()._store(_conv(), "7")

    assert StoredConversation.objects.get().scope is None


def test_deleting_one_scopes_thread_keeps_an_attachment_the_other_quotes(
    django_capture_on_commit_callbacks: Callable[..., Any],
) -> None:
    stored_attachment("shared")
    alpha, beta = DefaultConversationStore(scope="alpha"), DefaultConversationStore(scope="beta")
    alpha._store(_conv_with("shared"), "7")
    beta._store(_conv_with("shared"), "7")

    with django_capture_on_commit_callbacks(execute=True):
        alpha._remove("t1", "7")

    assert StoredAttachment.objects.filter(attachment_id="shared").exists()
    assert beta._fetch("t1", "7") is not None


def test_an_over_long_scope_is_refused_at_construction() -> None:
    with pytest.raises(IdentifierTooLongError) as raised:
        DefaultConversationStore(scope=too_long(StoredConversation, "scope"))

    assert raised.value.field == "scope"


def test_a_scoped_store_still_offers_unlink_and_keeps_allow_anonymous() -> None:
    store = DefaultConversationStore(scope="alpha", allow_anonymous=True)

    assert callable(store.unlink_parent)
    assert store._allow_anonymous


def test_a_lists_limit_counts_only_its_own_scopes_threads() -> None:
    alpha, beta = DefaultConversationStore(scope="alpha"), DefaultConversationStore(scope="beta")
    alpha._store(_conv("a1"), "7")
    alpha._store(_conv("a2"), "7")
    beta._store(_conv("b1"), "7")

    assert [m.thread_id for m in alpha._list("7", 1)] == ["a2"]


def _save(store: DefaultConversationStore, owner: str = "7", **titles: str) -> None:
    """One thread per keyword, saved in order, so the last is the newest."""
    for thread_id, title in titles.items():
        store._store(Conversation(thread_id=thread_id, messages=[]), owner)
        store._rename(thread_id, title, owner)


def _by_ids(store: DefaultConversationStore, *thread_ids: str) -> list[str]:
    found = async_to_sync(store.list_by_ids)(thread_ids, request=authed_request())
    return [meta.thread_id for meta in found]


def _by_title(store: DefaultConversationStore, text: str, **kwargs: Any) -> list[str]:
    found = async_to_sync(store.list_by_title)(
        text, request=authed_request(), **{"limit": 10, **kwargs}
    )
    return [meta.thread_id for meta in found]


@pytest.mark.parametrize("others", [0, 20])
def test_each_read_is_one_query_however_many_threads_the_owner_has(
    django_assert_num_queries: Any, others: int
) -> None:
    store = DefaultConversationStore()
    _save(store, **{f"o{i}": "Lunch" for i in range(others)}, t1="Budget one", t2="Budget two")

    with django_assert_num_queries(1):
        assert _by_ids(store, "t1", "t2") == ["t2", "t1"]
    with django_assert_num_queries(1):
        assert _by_title(store, "budget") == ["t2", "t1"]


def test_both_reads_answer_the_row_a_list_does() -> None:
    store = DefaultConversationStore()
    store._store(
        Conversation(
            thread_id="t1",
            messages=[{"id": "u1", "role": "user", "content": "book a flight"}],
            parent=ThreadRef("p1", "a"),
            routine_id="r1",
        ),
        "7",
    )
    listed = store._list("7", None)
    request = authed_request()

    assert listed[0].title == "book a flight"
    assert async_to_sync(store.list_by_ids)(["t1"], request=request) == listed
    assert async_to_sync(store.list_by_title)("flight", request=request, limit=1) == listed


def test_another_owners_thread_is_never_answered() -> None:
    store = DefaultConversationStore()
    _save(store, mine="Budget")
    _save(store, "99", theirs="Budget")

    assert _by_ids(store, "mine", "theirs") == ["mine"]
    assert _by_title(store, "Budget") == ["mine"]


@pytest.mark.parametrize("scoped", [False, True])
def test_an_anonymous_visitor_is_answered_only_their_own_threads(scoped: bool) -> None:
    store: Any = DefaultConversationStore(allow_anonymous=True)
    if scoped:
        store = ScopedConversationStore(store, scope="public")
    visitors = [anonymous_request(), anonymous_request()]
    for n, request in enumerate(visitors, start=1):
        request.session = SessionStore()
        async_to_sync(store.save)(Conversation(f"t{n}"), request=request)
        async_to_sync(store.rename)(f"t{n}", "Budget", request=request)

    for request, own in [(visitors[0], ["t1"]), (visitors[1], ["t2"]), (authed_request(), [])]:
        by_ids = async_to_sync(store.list_by_ids)(["t1", "t2"], request=request)
        by_title = async_to_sync(store.list_by_title)("Budget", request=request, limit=9)
        assert [meta.thread_id for meta in by_ids] == own
        assert [meta.thread_id for meta in by_title] == own


def test_another_scopes_thread_is_never_answered() -> None:
    alpha, beta = DefaultConversationStore(scope="alpha"), DefaultConversationStore(scope="beta")
    _save(alpha, a1="Budget")
    _save(beta, b1="Budget", b2="Budget")

    assert _by_ids(alpha, "a1", "b1") == ["a1"]
    assert _by_title(alpha, "Budget", limit=1) == ["a1"]


def test_unknown_and_repeated_ids_add_no_row() -> None:
    store = DefaultConversationStore()
    _save(store, t1="Budget")

    assert _by_ids(store, "t1", "absent", "t1") == ["t1"]


def test_no_ids_answer_nothing_without_a_query(django_assert_num_queries: Any) -> None:
    store = DefaultConversationStore()
    _save(store, t1="Budget")

    with django_assert_num_queries(0):
        assert _by_ids(store) == []


def test_ids_can_come_from_an_iterator() -> None:
    store = DefaultConversationStore()
    _save(store, t1="Budget")

    found = async_to_sync(store.list_by_ids)(iter(["t1"]), request=authed_request())

    assert [meta.thread_id for meta in found] == ["t1"]


def test_the_limit_keeps_the_newest_matches() -> None:
    store = DefaultConversationStore()
    _save(store, t1="Budget", t2="Budget", t3="Budget", t4="Lunch")

    assert _by_title(store, "budget", limit=2) == ["t3", "t2"]


@pytest.mark.parametrize("limit", [0, -1])
def test_a_limit_below_one_answers_nothing(limit: int) -> None:
    store = DefaultConversationStore()
    _save(store, t1="Budget", t2="Budget")

    assert _by_title(store, "budget", limit=limit) == []


def test_an_empty_text_answers_the_newest_threads() -> None:
    store = DefaultConversationStore()
    _save(store, t1="Budget", t2="", t3="Lunch")

    assert _by_title(store, "", limit=2) == ["t3", "t2"]


@pytest.mark.parametrize("text", ["%", "_", "\\"])
def test_a_wildcard_in_the_text_is_a_plain_character(text: str) -> None:
    store = DefaultConversationStore()
    _save(store, plain="Budget", literal=f"a{text}b")

    assert _by_title(store, text) == ["literal"]


def test_a_title_matches_anywhere_in_either_case_with_spaces_kept() -> None:
    store = DefaultConversationStore()
    _save(store, t1="The BUDGET plan")

    assert _by_title(store, "budget") == ["t1"]
    assert _by_title(store, "budget  plan") == []
    assert _by_title(store, "plan ") == []


@pytest.mark.skipif(connection.vendor != "sqlite", reason="how SQLite's LIKE folds case")
def test_sqlite_ignores_case_in_ascii_letters_alone() -> None:
    store = DefaultConversationStore()
    _save(store, t1="\u00c9COLE")

    assert _by_title(store, "\u00c9cole") == ["t1"]
    assert _by_title(store, "\u00e9cole") == []


@pytest.mark.parametrize("prefix", ["a_%:", "A:"])
def test_a_thread_id_prefix_is_matched_exactly_and_before_the_limit(prefix: str) -> None:
    store = DefaultConversationStore()
    _save(store, **{f"{prefix}t1": "Budget", "a:t2": "Budget", "abc:t3": "Budget"})

    assert _by_title(store, "Budget", limit=1, thread_id_prefix=prefix) == [f"{prefix}t1"]


def test_an_anonymous_request_is_refused_even_with_nothing_to_look_up() -> None:
    store = DefaultConversationStore()

    with pytest.raises(AnonymousOperationError):
        async_to_sync(store.list_by_ids)([], request=anonymous_request())
    with pytest.raises(AnonymousOperationError):
        async_to_sync(store.list_by_title)("", request=anonymous_request(), limit=0)
