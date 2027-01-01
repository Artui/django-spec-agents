from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterable
from typing import Any, cast

from asgiref.sync import sync_to_async
from django.http import HttpRequest

from django_spec_agents.persistence.types.conversation import Conversation
from django_spec_agents.persistence.types.conversation_meta import ConversationMetaList
from django_spec_agents.persistence.utils import (
    offer,
    offers_all,
    overridden_since,
    resolve_owner_id,
)


class ModelConversationStore(ABC):
    """Abstract base for a model-backed (or any sync) ``ConversationStore``.

    Provides the async wrapping and per-request owner scoping; a subclass
    implements the three abstract *synchronous* row operations (``_fetch`` /
    ``_store`` / ``_remove``) against its own Django model, and may override
    ``_list`` / ``_exists`` / ``_rename``. Model-agnostic on purpose — the package
    ships no concrete model, so it forces no migration and consumers define the
    fields and the owner relation.

    Each hook receives the resolved ``owner_id`` (the user's id, or
    ``anon:<session key>`` for an anonymous visitor when ``allow_anonymous`` is
    on; otherwise the request is refused before the hook runs) and **must**
    filter by it, so threads never cross users.

    ``allow_anonymous`` governs whether anonymous requests are served. ``False``
    refuses them rather than collapsing every anonymous visitor into one shared
    owner bucket where they could read and delete each other's data. It is a
    *store* policy, so two endpoints sharing a store necessarily agree on it.
    Pass it explicitly: this substrate reads no Django settings.

    ``unlink_parent`` (see
    [`UnlinkableConversationStore`][django_spec_agents.UnlinkableConversationStore])
    is offered only by a subclass that defines a synchronous
    ``_unlink_parent(thread_id, owner_id)`` hook, which clears that owner's
    thread's parent link and lineage, keeping a lineage that has a chain. A subclass
    without one is not unlinkable, so a transport never believes a link it cannot clear
    was cleared.

    ``list_by_ids`` and ``list_by_title`` (see
    [`SearchableConversationStore`][django_spec_agents.SearchableConversationStore])
    are offered the same way, only by a subclass that defines both synchronous hooks,
    ``_list_by_ids(thread_ids, owner_id)`` and
    ``_list_by_title(text, owner_id, limit, thread_id_prefix)``. The hooks get the ids
    as a set, and a ``limit`` of zero or more.

    ``save_existing`` (see
    [`ConditionalConversationStore`][django_spec_agents.ConditionalConversationStore])
    is offered only by a subclass that defines a synchronous
    ``_store_existing(conversation, owner_id, unchanged_since)`` hook, which checks and
    writes in one transaction and answers whether it wrote. A class that overrides ``save``
    below the one with the hook is not offered it, since it would pass that ``save`` by:
    define the hook again, or ``save_existing``, beside it.

    Example:

        class MyStore(ModelConversationStore):
            def _fetch(self, thread_id, owner_id):
                row = MyConversation.objects.filter(
                    thread_id=thread_id, owner_id=owner_id,
                ).first()
                return None if row is None else Conversation(...)
            def _store(self, conversation, owner_id): ...
            def _remove(self, thread_id, owner_id): ...
    """

    # A class-level default, so a subclass that skips super() refuses anonymous requests.
    _allow_anonymous: bool = False

    def __init__(self, *, allow_anonymous: bool = False) -> None:
        """A subclass overriding this must call ``super().__init__()``."""
        self._allow_anonymous: bool = allow_anonymous
        if callable(getattr(self, "_unlink_parent", None)):
            offer(self, unlink_parent=self._unlink_parent_offered)
        if callable(getattr(self, "_store_existing", None)) and not overridden_since(
            self, "save", "_store_existing"
        ):
            offer(self, save_existing=self._save_existing_offered)
        if offers_all(self, "_list_by_ids", "_list_by_title"):
            offer(
                self,
                list_by_ids=self._list_by_ids_offered,
                list_by_title=self._list_by_title_offered,
            )

    async def load(self, thread_id: str, *, request: HttpRequest) -> Conversation | None:
        return await sync_to_async(self._load)(thread_id, request)

    async def save(self, conversation: Conversation, *, request: HttpRequest) -> None:
        await sync_to_async(self._save)(conversation, request)

    async def delete(self, thread_id: str, *, request: HttpRequest) -> None:
        await sync_to_async(self._delete)(thread_id, request)

    async def list(self, *, request: HttpRequest, limit: int | None = None) -> ConversationMetaList:
        return await sync_to_async(self._list_scoped)(request, limit)

    async def exists(self, thread_id: str, *, request: HttpRequest) -> bool:
        return await sync_to_async(self._exists_scoped)(thread_id, request)

    async def rename(self, thread_id: str, title: str, *, request: HttpRequest) -> None:
        await sync_to_async(self._rename_scoped)(thread_id, title, request)

    async def _unlink_parent_offered(self, thread_id: str, *, request: HttpRequest) -> None:
        await sync_to_async(self._unlink_parent_scoped)(thread_id, request)

    async def _save_existing_offered(
        self,
        conversation: Conversation,
        *,
        request: HttpRequest,
        unchanged_since: Conversation | None = None,
    ) -> bool:
        return await sync_to_async(self._save_existing_scoped)(
            conversation, request, unchanged_since
        )

    async def _list_by_ids_offered(
        self, thread_ids: Iterable[str], *, request: HttpRequest
    ) -> ConversationMetaList:
        return await sync_to_async(self._list_by_ids_scoped)(frozenset(thread_ids), request)

    async def _list_by_title_offered(
        self, text: str, *, request: HttpRequest, limit: int, thread_id_prefix: str = ""
    ) -> ConversationMetaList:
        return await sync_to_async(self._list_by_title_scoped)(
            text, request, max(limit, 0), thread_id_prefix
        )

    # resolve_owner_id may create a session row, so this must not run on the event loop.
    def _load(self, thread_id: str, request: HttpRequest) -> Conversation | None:
        return self._fetch(
            thread_id, resolve_owner_id(request, allow_anonymous=self._allow_anonymous)
        )

    def _save(self, conversation: Conversation, request: HttpRequest) -> None:
        self._store(conversation, resolve_owner_id(request, allow_anonymous=self._allow_anonymous))

    def _delete(self, thread_id: str, request: HttpRequest) -> None:
        self._remove(thread_id, resolve_owner_id(request, allow_anonymous=self._allow_anonymous))

    def _list_scoped(self, request: HttpRequest, limit: int | None) -> ConversationMetaList:
        return self._list(resolve_owner_id(request, allow_anonymous=self._allow_anonymous), limit)

    def _exists_scoped(self, thread_id: str, request: HttpRequest) -> bool:
        return self._exists(
            thread_id, resolve_owner_id(request, allow_anonymous=self._allow_anonymous)
        )

    def _rename_scoped(self, thread_id: str, title: str, request: HttpRequest) -> None:
        self._rename(
            thread_id, title, resolve_owner_id(request, allow_anonymous=self._allow_anonymous)
        )

    def _unlink_parent_scoped(self, thread_id: str, request: HttpRequest) -> None:
        cast("Any", self)._unlink_parent(
            thread_id, resolve_owner_id(request, allow_anonymous=self._allow_anonymous)
        )

    def _save_existing_scoped(
        self, conversation: Conversation, request: HttpRequest, unchanged_since: Conversation | None
    ) -> bool:
        owner_id = resolve_owner_id(request, allow_anonymous=self._allow_anonymous)
        return cast("Any", self)._store_existing(conversation, owner_id, unchanged_since)

    def _list_by_ids_scoped(
        self, thread_ids: frozenset[str], request: HttpRequest
    ) -> ConversationMetaList:
        return cast("Any", self)._list_by_ids(
            thread_ids, resolve_owner_id(request, allow_anonymous=self._allow_anonymous)
        )

    def _list_by_title_scoped(
        self, text: str, request: HttpRequest, limit: int, thread_id_prefix: str
    ) -> ConversationMetaList:
        owner_id = resolve_owner_id(request, allow_anonymous=self._allow_anonymous)
        return cast("Any", self)._list_by_title(text, owner_id, limit, thread_id_prefix)

    @abstractmethod
    def _fetch(self, thread_id: str, owner_id: str | None) -> Conversation | None: ...

    @abstractmethod
    def _store(self, conversation: Conversation, owner_id: str | None) -> None: ...

    @abstractmethod
    def _remove(self, thread_id: str, owner_id: str | None) -> None: ...

    def _list(self, owner_id: str | None, limit: int | None) -> ConversationMetaList:
        """Owner-scoped thread metadata for the drawer."""
        return []

    def _exists(self, thread_id: str, owner_id: str | None) -> bool:
        """Owner-scoped presence check, probing via ``_fetch`` by default."""
        return self._fetch(thread_id, owner_id) is not None

    def _rename(self, thread_id: str, title: str, owner_id: str | None) -> None:
        """Persist a renamed display title."""
        return None


__all__ = ["ModelConversationStore"]
