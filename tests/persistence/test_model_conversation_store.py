from __future__ import annotations

from collections.abc import Collection
from typing import Any

import pytest

from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.persistence.model_conversation_store import ModelConversationStore
from django_spec_agents.persistence.scoped_conversation_store import ScopedConversationStore
from django_spec_agents.persistence.types.conversation import Conversation
from django_spec_agents.persistence.types.conversation_meta import ConversationMeta
from django_spec_agents.persistence.types.thread_ref import ThreadRef
from tests.request_helpers import authed_request


class _DictStore(ModelConversationStore):
    """A dict-backed subclass exercising the base's async + owner plumbing."""

    def __init__(self) -> None:
        super().__init__()
        self.rows: dict[tuple[str | None, str], Conversation] = {}

    def _fetch(self, thread_id: str, owner_id: str | None) -> Conversation | None:
        return self.rows.get((owner_id, thread_id))

    def _store(self, conversation: Conversation, owner_id: str | None) -> None:
        self.rows[(owner_id, conversation.thread_id)] = conversation

    def _remove(self, thread_id: str, owner_id: str | None) -> None:
        self.rows.pop((owner_id, thread_id), None)


async def test_base_wraps_sync_ops_with_owner_scoping() -> None:
    store = _DictStore()
    request = authed_request()
    conv = Conversation(thread_id="t1")

    await store.save(conv, request=request)
    assert await store.load("t1", request=request) is conv
    assert ("7", "t1") in store.rows  # scoped to the resolved owner id

    await store.delete("t1", request=request)
    assert await store.load("t1", request=request) is None


async def test_list_defaults_to_empty_for_subclasses_that_dont_override() -> None:
    # ``_DictStore`` doesn't override ``_list`` — listing stays opt-in.
    assert await _DictStore().list(request=authed_request()) == []


class _ListableStore(_DictStore):
    def _list(self, owner_id: str | None, limit: int | None) -> list[ConversationMeta]:
        metas = [
            ConversationMeta(thread_id=thread_id, title=thread_id, owner_id=owner)
            for (owner, thread_id) in self.rows
            if owner == owner_id
        ]
        return metas[:limit] if limit is not None else metas


async def test_list_uses_subclass_override_and_owner_scoping() -> None:
    store = _ListableStore()
    request = authed_request()
    await store.save(Conversation(thread_id="t1"), request=request)
    await store.save(Conversation(thread_id="t2"), request=request)
    store.rows[("99", "other")] = Conversation(thread_id="other")  # a different owner

    metas = await store.list(request=request)
    assert sorted(meta.thread_id for meta in metas) == ["t1", "t2"]


async def test_rename_defaults_to_noop_for_subclasses_that_dont_override() -> None:
    assert await _DictStore().rename("t1", "x", request=authed_request()) is None


class _RenamableStore(_DictStore):
    def __init__(self) -> None:
        super().__init__()
        self.renames: list[tuple[str | None, str, str]] = []

    def _rename(self, thread_id: str, title: str, owner_id: str | None) -> None:
        self.renames.append((owner_id, thread_id, title))


async def test_rename_uses_subclass_override_with_owner_scoping() -> None:
    store = _RenamableStore()
    await store.rename("t1", "Renamed", request=authed_request())
    assert store.renames == [("7", "t1", "Renamed")]


async def test_exists_defaults_to_the_fetch_probe() -> None:
    store = _DictStore()
    request = authed_request()
    await store.save(Conversation(thread_id="t1"), request=request)
    assert await store.exists("t1", request=request) is True
    assert await store.exists("absent", request=request) is False


def test_a_subclass_without_the_unlink_hook_does_not_offer_unlink() -> None:
    assert not hasattr(_DictStore(), "unlink_parent")


class _UnlinkingStore(_DictStore):
    def _unlink_parent(self, thread_id: str, owner_id: str | None) -> None:
        conversation = self.rows[(owner_id, thread_id)]
        self.rows[(owner_id, thread_id)] = Conversation(thread_id=conversation.thread_id)


async def test_unlink_calls_the_hook_with_the_resolved_owner() -> None:
    store = _UnlinkingStore()
    request = authed_request()
    await store.save(Conversation(thread_id="t1", parent=ThreadRef("p1")), request=request)

    await store.unlink_parent("t1", request=request)

    assert store.rows[("7", "t1")].parent is None


class _ConditionalStore(_DictStore):
    def __init__(self) -> None:
        super().__init__()
        self.calls: list[tuple[object, ...]] = []

    def _store_existing(
        self, conversation: Conversation, owner_id: str | None, unchanged_since: Conversation | None
    ) -> bool:
        self.calls.append((conversation, owner_id, unchanged_since))
        return unchanged_since is None


async def test_a_conditional_save_calls_the_hook_with_the_resolved_owner() -> None:
    store, thread, read = _ConditionalStore(), Conversation("t1"), Conversation("t1", ["m1"])
    request = authed_request()

    assert await store.save_existing(thread, request=request) is True
    assert await store.save_existing(thread, request=request, unchanged_since=read) is False

    assert store.calls == [(thread, "7", None), (thread, "7", read)]


def test_a_subclass_without_the_conditional_hook_does_not_offer_the_save() -> None:
    assert not hasattr(_DictStore(), "save_existing")


async def _own_save(self: Any, conversation: Conversation, *, request: Any) -> None:
    """A host's save that changes what is written, such as to redact it."""


@pytest.mark.parametrize("base", [_ConditionalStore, DefaultConversationStore])
def test_a_subclass_that_overrides_save_alone_does_not_offer_the_conditional_save(
    base: type,
) -> None:
    mixin = type("_Redacting", (), {"save": _own_save})
    for store in (
        type("_Own", (base,), {"save": _own_save})(),
        type("_Mixed", (mixin, base), {})(),
    ):
        assert not hasattr(store, "save_existing")
        assert not hasattr(ScopedConversationStore(store, scope="a"), "save_existing")


def test_a_subclass_that_overrides_save_and_the_hook_offers_the_conditional_save() -> None:
    hook = _ConditionalStore.__dict__["_store_existing"]
    both = type("_Both", (_DictStore,), {"save": _own_save, "_store_existing": hook})
    later = type(
        "_Later", (type("_Own", (_DictStore,), {"save": _own_save}),), {"_store_existing": hook}
    )

    assert hasattr(both(), "save_existing")
    assert hasattr(later(), "save_existing")


def test_a_hook_set_on_the_store_itself_offers_the_conditional_save() -> None:
    def start(self: Any) -> None:
        self._store_existing = _ConditionalStore.__dict__["_store_existing"].__get__(self)
        _DictStore.__init__(self)

    store = type("_Set", (_DictStore,), {"__init__": start, "save": _own_save})()

    assert hasattr(store, "save_existing")


class _SearchableStore(_DictStore):
    def __init__(self) -> None:
        super().__init__()
        self.calls: list[tuple[object, ...]] = []

    def _list_by_ids(
        self, thread_ids: Collection[str], owner_id: str | None
    ) -> list[ConversationMeta]:
        self.calls.append((sorted(thread_ids), owner_id))
        return [ConversationMeta(thread_id="t1", title="One")]

    def _list_by_title(
        self, text: str, owner_id: str | None, limit: int, thread_id_prefix: str
    ) -> list[ConversationMeta]:
        self.calls.append((text, owner_id, limit, thread_id_prefix))
        return [ConversationMeta(thread_id="t2", title="Two")]


async def test_the_search_hooks_get_the_resolved_owner_and_a_clean_input() -> None:
    store = _SearchableStore()
    request = authed_request()

    by_ids = await store.list_by_ids(iter(["t2", "t1", "t2"]), request=request)
    by_title = await store.list_by_title("one", request=request, limit=5)
    await store.list_by_title("", request=request, limit=-1, thread_id_prefix="a:")

    assert [meta.thread_id for meta in (*by_ids, *by_title)] == ["t1", "t2"]
    assert store.calls == [(["t1", "t2"], "7"), ("one", "7", 5, ""), ("", "7", 0, "a:")]


@pytest.mark.parametrize("missing", ["_list_by_ids", "_list_by_title"])
def test_a_subclass_with_one_search_hook_offers_neither_read(missing: str) -> None:
    store = type("_Half", (_SearchableStore,), {missing: None})()

    assert not hasattr(store, "list_by_ids")
    assert not hasattr(store, "list_by_title")


@pytest.mark.parametrize("name", ["unlink_parent", "save_existing", "list_by_ids", "list_by_title"])
def test_a_subclass_keeps_its_own_method_of_an_offered_name(name: str) -> None:
    def own(self: Any) -> str:
        return "own"

    store = type("_Own", (DefaultConversationStore,), {name: own})()

    assert getattr(store, name)() == "own"
