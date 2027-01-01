from __future__ import annotations

from typing import Any

import pytest
from django.test import RequestFactory

from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.contrib.store.models import StoredConversation
from django_spec_agents.persistence.identifier_too_long_error import IdentifierTooLongError
from django_spec_agents.persistence.scoped_conversation_store import ScopedConversationStore
from django_spec_agents.persistence.types.conversation import Conversation
from django_spec_agents.persistence.types.conversation_meta import ConversationMeta
from django_spec_agents.persistence.types.conversation_store import ConversationStore
from django_spec_agents.persistence.types.thread_ref import ThreadRef
from tests.request_helpers import authed_request


class _MemoryStore:
    """A store keyed exactly the way the real ones are: by thread id."""

    def __init__(self) -> None:
        self.rows: dict[str, Conversation] = {}
        self.titles: dict[str, str] = {}

    async def load(self, thread_id, *, request):  # noqa: ANN001, ANN202, ARG002
        return self.rows.get(thread_id)

    async def save(self, conversation, *, request):  # noqa: ANN001, ANN202, ARG002
        self.rows[conversation.thread_id] = conversation

    async def delete(self, thread_id, *, request):  # noqa: ANN001, ANN202, ARG002
        self.rows.pop(thread_id, None)

    async def list(self, *, request, limit=None):  # noqa: ANN001, ANN202, ARG002
        return [ConversationMeta(thread_id=t, title=t) for t in self.rows]

    async def exists(self, thread_id, *, request):  # noqa: ANN001, ANN202, ARG002
        return thread_id in self.rows

    async def rename(self, thread_id, title, *, request):  # noqa: ANN001, ANN202, ARG002
        self.titles[thread_id] = title


@pytest.fixture
def request_() -> object:
    return RequestFactory().post("/agent/")


async def test_two_scopes_over_one_store_do_not_see_each_others_threads(request_) -> None:
    """Unscoped, a thread from /internal/agent would show in /public/agent's history."""
    inner = _MemoryStore()
    internal = ScopedConversationStore(inner, scope="internal")
    public = ScopedConversationStore(inner, scope="public")

    await internal.save(Conversation(thread_id="t1", messages=[]), request=request_)

    assert await internal.load("t1", request=request_) is not None
    assert await public.load("t1", request=request_) is None
    assert await public.exists("t1", request=request_) is False
    assert [m.thread_id for m in await public.list(request=request_)] == []


async def test_the_scope_never_reaches_the_client(request_) -> None:
    """Only the storage key is prefixed — the client's ids round-trip unchanged."""
    inner = _MemoryStore()
    scoped = ScopedConversationStore(inner, scope="internal")

    await scoped.save(Conversation(thread_id="t1", messages=[]), request=request_)

    assert "internal:t1" in inner.rows
    loaded = await scoped.load("t1", request=request_)
    assert loaded is not None
    assert loaded.thread_id == "t1"
    assert [m.thread_id for m in await scoped.list(request=request_)] == ["t1"]


async def test_delete_and_rename_are_scoped(request_) -> None:
    inner = _MemoryStore()
    internal = ScopedConversationStore(inner, scope="internal")
    public = ScopedConversationStore(inner, scope="public")
    await internal.save(Conversation(thread_id="t1", messages=[]), request=request_)

    # A same-id delete from the other scope must not touch it.
    await public.delete("t1", request=request_)
    assert await internal.exists("t1", request=request_) is True

    await internal.rename("t1", "Renamed", request=request_)
    assert inner.titles == {"internal:t1": "Renamed"}

    await internal.delete("t1", request=request_)
    assert await internal.exists("t1", request=request_) is False


async def test_an_unprefixed_row_is_left_alone(request_) -> None:
    """Rows written without a scope keep their own ids — the unkey is a strip, not a slice."""
    inner = _MemoryStore()
    inner.rows["legacy"] = Conversation(thread_id="legacy", messages=[])
    scoped = ScopedConversationStore(inner, scope="internal")

    assert [m.thread_id for m in await scoped.list(request=request_)] == []
    assert "legacy" in inner.rows


async def test_a_scope_name_cannot_extend_another_scopes_name(request_) -> None:
    """The reproduction, and the reason the separator is reserved."""
    inner = _MemoryStore()
    ScopedConversationStore(inner, scope="admin")

    with pytest.raises(ValueError, match="scope"):
        ScopedConversationStore(inner, scope="admin:readonly")


async def test_the_partition_holds_for_a_scope_that_merely_shares_a_prefix(request_) -> None:
    """``admin`` and ``administrators`` are two scopes: the separator ends the scope."""
    inner = _MemoryStore()
    admin = ScopedConversationStore(inner, scope="admin")
    administrators = ScopedConversationStore(inner, scope="administrators")

    await administrators.save(Conversation(thread_id="t1", messages=[]), request=request_)

    assert [m.thread_id for m in await admin.list(request=request_)] == []
    assert await admin.load("t1", request=request_) is None


class _CheckingStore(_MemoryStore):
    """A store that can preflight its ids, recording what it was asked to check."""

    def __init__(self) -> None:
        super().__init__()
        self.checked: list[dict[str, str | None]] = []

    def check_identifiers(self, **ids: str | None) -> None:
        self.checked.append(ids)


def test_a_wrapper_over_a_store_without_the_check_does_not_offer_one() -> None:
    scoped = ScopedConversationStore(_MemoryStore(), scope="internal")

    assert not hasattr(scoped, "check_identifiers")
    assert isinstance(scoped, ConversationStore)


def test_the_check_is_forwarded_with_the_scope_applied_to_the_thread_id() -> None:
    inner = _CheckingStore()
    scoped = ScopedConversationStore(inner, scope="internal")

    scoped.check_identifiers(thread_id="t1", run_id="r1")

    assert inner.checked == [{"thread_id": "internal:t1", "run_id": "r1"}]
    assert isinstance(scoped, ConversationStore)


def test_the_check_without_a_thread_id_forwards_the_ids_untouched() -> None:
    inner = _CheckingStore()

    ScopedConversationStore(inner, scope="internal").check_identifiers(run_id="r1")

    assert inner.checked == [{"run_id": "r1"}]


def test_the_prefix_counts_against_the_inner_column() -> None:
    scoped = ScopedConversationStore(DefaultConversationStore(), scope="internal")
    room = StoredConversation._meta.get_field("thread_id").max_length - len("internal:")

    scoped.check_identifiers(thread_id="x" * room)
    with pytest.raises(IdentifierTooLongError, match=f"^thread_id is {room + 1} characters"):
        scoped.check_identifiers(thread_id="x" * (room + 1))


def test_a_scoped_refusal_counts_the_thread_id_the_client_sent() -> None:
    scoped = ScopedConversationStore(DefaultConversationStore(), scope="internal")
    room = StoredConversation._meta.get_field("thread_id").max_length - len("internal:")

    with pytest.raises(
        IdentifierTooLongError,
        match=f"^thread_id is {room + 1} characters, over its {room}-character limit in this",
    ) as caught:
        scoped.check_identifiers(thread_id="x" * (room + 1))

    assert (caught.value.field, caught.value.length, caught.value.limit) == (
        "thread_id",
        room + 1,
        room,
    )


async def test_a_scoped_save_refusal_counts_the_thread_id_the_client_sent() -> None:
    scoped = ScopedConversationStore(DefaultConversationStore(), scope="internal")
    room = StoredConversation._meta.get_field("thread_id").max_length - len("internal:")

    with pytest.raises(IdentifierTooLongError, match=f"^thread_id is {room + 1} characters"):
        await scoped.save(
            Conversation(thread_id="x" * (room + 1), messages=[]), request=authed_request()
        )


def test_a_scoped_refusal_of_another_id_is_left_as_the_store_raised_it() -> None:
    with pytest.raises(IdentifierTooLongError, match="^run_id is 256 characters"):
        ScopedConversationStore(_RefusingStore(), scope="internal").check_identifiers(
            thread_id="t1"
        )


class _RefusingStore(_MemoryStore):
    def check_identifiers(self, **ids: str | None) -> None:  # noqa: ARG002
        raise IdentifierTooLongError("run_id is 256 characters, over its 255-character limit")


async def test_a_scoped_save_refusal_of_another_id_is_left_as_the_store_raised_it() -> None:
    scoped = ScopedConversationStore(DefaultConversationStore(), scope="internal")

    with pytest.raises(IdentifierTooLongError, match="^owner_id is 256 characters"):
        await scoped.save(
            Conversation(thread_id="t1", messages=[]), request=authed_request("x" * 256)
        )


class _VagueStore(_MemoryStore):
    def check_identifiers(self, **ids: str | None) -> None:  # noqa: ARG002
        raise IdentifierTooLongError("thread_id is too long", field="thread_id")


def test_a_scoped_refusal_that_names_no_limit_is_left_as_the_store_raised_it() -> None:
    with pytest.raises(IdentifierTooLongError, match="^thread_id is too long$"):
        ScopedConversationStore(_VagueStore(), scope="internal").check_identifiers(thread_id="t1")


class _StrictStore(_MemoryStore):
    def check_identifiers(self, **ids: str | None) -> None:  # noqa: ARG002
        raise IdentifierTooLongError("thread_id is required", field="thread_id", limit=5)


def test_a_thread_id_refusal_without_a_thread_id_sent_is_left_as_the_store_raised_it() -> None:
    with pytest.raises(IdentifierTooLongError, match="^thread_id is required$"):
        ScopedConversationStore(_StrictStore(), scope="internal").check_identifiers(run_id="r1")


@pytest.mark.django_db(transaction=True)
async def test_a_parent_link_round_trips_across_two_scopes() -> None:
    store = DefaultConversationStore()
    request = authed_request("7")
    parents = ScopedConversationStore(store, scope="a")
    children = ScopedConversationStore(store, scope="b")
    await parents.save(Conversation(thread_id="t1", messages=[]), request=request)
    link = ThreadRef(thread_id="t1", scope="a")

    await children.save(Conversation(thread_id="t1", messages=[], parent=link), request=request)

    loaded = await children.load("t1", request=request)
    assert loaded is not None
    assert loaded.parent == link
    assert [meta.parent for meta in await children.list(request=request)] == [link]
    assert [meta.parent for meta in await parents.list(request=request)] == [None]
    assert await ScopedConversationStore(store, scope=link.scope).exists(
        link.thread_id, request=request
    )


class _UnlinkingStore(_MemoryStore):
    def __init__(self) -> None:
        super().__init__()
        self.unlinked: list[str] = []

    async def unlink_parent(self, thread_id, *, request):  # noqa: ANN001, ANN202, ARG002
        self.unlinked.append(thread_id)


def test_a_wrapper_over_a_store_without_unlink_does_not_offer_one() -> None:
    scoped = ScopedConversationStore(_MemoryStore(), scope="internal")

    assert not hasattr(scoped, "unlink_parent")
    assert isinstance(scoped, ConversationStore)


async def test_unlink_is_forwarded_with_the_scope_applied(request_) -> None:
    inner = _UnlinkingStore()

    await ScopedConversationStore(inner, scope="internal").unlink_parent("t1", request=request_)

    assert inner.unlinked == ["internal:t1"]


@pytest.mark.django_db(transaction=True)
async def test_a_scoped_child_loads_unlinked_after_unlinking() -> None:
    request = authed_request()
    scoped = ScopedConversationStore(DefaultConversationStore(), scope="b")
    child = Conversation(thread_id="c", messages=[], parent=ThreadRef("p", "a"))
    await scoped.save(child, request=request)

    await scoped.unlink_parent("c", request=request)

    loaded = await scoped.load("c", request=request)
    assert loaded is not None
    assert (loaded.thread_id, loaded.parent, loaded.lineage) == ("c", None, None)


class _Proxy:
    def __init__(self, target: Any) -> None:
        self.target = target

    def __getattr__(self, name: str) -> Any:
        return getattr(self.target, name)


async def test_unlink_is_offered_over_a_proxy_that_forwards_it(request_) -> None:
    inner = _UnlinkingStore()
    scoped = ScopedConversationStore(_Proxy(inner), scope="internal")

    await scoped.unlink_parent("t1", request=request_)

    assert inner.unlinked == ["internal:t1"]


@pytest.mark.parametrize("value", [None, "unlink"])
def test_an_unlink_attribute_that_is_not_callable_is_not_offered(value: object) -> None:
    inner = _MemoryStore()
    inner.unlink_parent = value  # ty: ignore[unresolved-attribute]

    assert not hasattr(ScopedConversationStore(inner, scope="internal"), "unlink_parent")


class _ConditionalStore(_MemoryStore):
    def __init__(self) -> None:
        super().__init__()
        self.asked: list[tuple[str, str | None]] = []

    async def save_existing(self, conversation, *, request, unchanged_since=None):  # noqa: ANN001, ANN202, ARG002
        read = None if unchanged_since is None else unchanged_since.thread_id
        self.asked.append((conversation.thread_id, read))
        return read is None


def test_a_wrapper_over_a_store_without_a_conditional_save_does_not_offer_one() -> None:
    inner = _MemoryStore()
    assert not hasattr(ScopedConversationStore(inner, scope="a"), "save_existing")

    inner.save_existing = None  # ty: ignore[unresolved-attribute]
    assert not hasattr(ScopedConversationStore(inner, scope="a"), "save_existing")


async def test_a_conditional_save_is_forwarded_with_the_scope_and_its_answer(request_) -> None:
    inner = _ConditionalStore()
    scoped = ScopedConversationStore(_Proxy(inner), scope="a")
    thread = Conversation("t1")

    assert await scoped.save_existing(thread, request=request_) is True
    assert await scoped.save_existing(thread, request=request_, unchanged_since=thread) is False

    assert inner.asked == [("a:t1", None), ("a:t1", "a:t1")]


@pytest.mark.django_db(transaction=True)
async def test_a_conditional_save_refuses_a_long_id_at_the_length_the_client_sent() -> None:
    class Checking(DefaultConversationStore):
        def _store_existing(self, conversation, owner_id, unchanged_since):  # noqa: ANN001, ANN202, ARG002
            self.check_identifiers(thread_id=conversation.thread_id)

    scoped = ScopedConversationStore(Checking(), scope="internal")

    with pytest.raises(IdentifierTooLongError) as raised:
        await scoped.save_existing(Conversation("t" * 300), request=authed_request())

    assert raised.value.length == 300


def _holding(*names: str) -> Conversation:
    return Conversation("t1", [{"id": name} for name in names])


@pytest.mark.django_db(transaction=True)
async def test_a_scoped_store_saves_its_own_thread_alone() -> None:
    request = authed_request()
    inner = DefaultConversationStore()
    scoped = ScopedConversationStore(inner, scope="a")
    await inner.save(_holding("plain"), request=request)

    assert await scoped.save_existing(_holding("x"), request=request) is False

    await scoped.save(_holding("m1"), request=request)
    read = await scoped.load("t1", request=request)
    first = await scoped.save_existing(_holding("m1", "m2"), request=request, unchanged_since=read)
    second = await scoped.save_existing(_holding("m1", "m3"), request=request, unchanged_since=read)

    assert (first, second) == (True, False)
    plain = await inner.load("t1", request=request)
    assert plain is not None
    assert [message["id"] for message in plain.messages] == ["plain"]


@pytest.mark.django_db(transaction=True)
async def test_a_scoped_search_answers_the_ids_the_client_sent() -> None:
    request, store = authed_request(), DefaultConversationStore()
    a, b = ScopedConversationStore(store, scope="a"), ScopedConversationStore(store, scope="b")
    for scoped in (a, b):
        await scoped.save(Conversation(thread_id="t1", messages=[]), request=request)
    await b.save(Conversation(thread_id="t2", messages=[]), request=request)

    by_ids = await a.list_by_ids(["t1", "t2", "b:t2"], request=request)
    by_title = await a.list_by_title("new", request=request, limit=10)

    assert [meta.thread_id for meta in by_ids] == ["t1"]
    assert [meta.thread_id for meta in by_title] == ["t1"]


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("sibling", ["busy", "QUIET", "quiet2"])
async def test_a_scoped_search_limit_counts_only_its_own_scope(sibling: str) -> None:
    request, store = authed_request(), DefaultConversationStore()
    quiet = ScopedConversationStore(store, scope="quiet")
    busy = ScopedConversationStore(store, scope=sibling)
    for thread_id in ("q1", "q2", "q3"):
        await quiet.save(Conversation(thread_id=thread_id, messages=[]), request=request)
    for number in range(10):
        await busy.save(Conversation(thread_id=f"b{number}", messages=[]), request=request)

    found = await quiet.list_by_title("new", request=request, limit=2)

    assert [meta.thread_id for meta in found] == ["q3", "q2"]


@pytest.mark.django_db(transaction=True)
async def test_a_scope_inside_a_scope_searches_its_own_threads() -> None:
    request, store = authed_request(), DefaultConversationStore()
    middle = ScopedConversationStore(store, scope="a")
    nested = ScopedConversationStore(middle, scope="b")
    await nested.save(Conversation(thread_id="t1", messages=[]), request=request)
    await middle.save(Conversation(thread_id="t2", messages=[]), request=request)

    by_ids = await nested.list_by_ids(["t1", "t2"], request=request)
    by_title = await nested.list_by_title("new", request=request, limit=1)

    assert [meta.thread_id for meta in by_ids] == ["t1"]
    assert [meta.thread_id for meta in by_title] == ["t1"]


@pytest.mark.parametrize("name", ["list_by_ids", "list_by_title"])
def test_a_wrapper_over_a_store_with_one_search_read_offers_neither(name: str) -> None:
    inner = _MemoryStore()
    setattr(inner, name, inner.list)
    scoped = ScopedConversationStore(inner, scope="internal")

    assert not hasattr(scoped, "list_by_ids")
    assert not hasattr(scoped, "list_by_title")


def test_search_is_offered_over_a_proxy_that_forwards_it() -> None:
    scoped = ScopedConversationStore(_Proxy(DefaultConversationStore()), scope="internal")

    assert callable(scoped.list_by_ids)
    assert callable(scoped.list_by_title)


@pytest.mark.parametrize(
    "name",
    ["check_identifiers", "unlink_parent", "save_existing", "list_by_ids", "list_by_title"],
)
def test_a_subclass_keeps_its_own_method_of_an_offered_name(name: str) -> None:
    def own(self: Any) -> str:
        return "own"

    store = type("_Own", (ScopedConversationStore,), {name: own})(
        DefaultConversationStore(), scope="a"
    )

    assert getattr(store, name)() == "own"
