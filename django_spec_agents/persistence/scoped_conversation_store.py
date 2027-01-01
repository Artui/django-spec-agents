from __future__ import annotations

import dataclasses
from collections.abc import Iterable
from typing import Any, cast

from django.http import HttpRequest

from django_spec_agents.persistence.identifier_too_long_error import IdentifierTooLongError
from django_spec_agents.persistence.types.conditional_conversation_store import (
    ConditionalConversationStore,
)
from django_spec_agents.persistence.types.conversation import Conversation
from django_spec_agents.persistence.types.conversation_meta import ConversationMetaList
from django_spec_agents.persistence.types.conversation_store import ConversationStore
from django_spec_agents.persistence.types.searchable_conversation_store import (
    SearchableConversationStore,
)
from django_spec_agents.persistence.types.unlinkable_conversation_store import (
    UnlinkableConversationStore,
)
from django_spec_agents.persistence.utils import offer, offers_all


class ScopedConversationStore:
    """Partition another
    [`ConversationStore`][django_spec_agents.ConversationStore] by a scope
    name.

    Stores key threads by ``(owner_id, thread_id)``. Two AG-UI endpoints sharing
    one store therefore share one user's thread list: a conversation started at
    ``/internal/agent`` appears in ``/public/agent``'s history drawer and can be
    resumed there — under the *public* agent's model, tools and guard policy.

    Wrapping fixes that without a migration:

        internal = AGUIServer(
            registry,
            conversation_store=ScopedConversationStore(store, scope="internal"),
        )
        public = AGUIServer(
            registry,
            conversation_store=ScopedConversationStore(store, scope="public"),
        )

    The partition is a thread-id prefix, so this composes with any
    implementation, third-party ones included, where a ``scope`` column would
    mean a migration and a breaking change to the
    [`ConversationStore`][django_spec_agents.ConversationStore]
    protocol every custom store implements.

    **Opt in explicitly.** A transport does not wrap by itself: doing so from its
    namespace would silently orphan the whole thread history of an existing
    single-endpoint project the moment it set one.

    ``check_identifiers`` is forwarded, with the prefix applied to ``thread_id``,
    only when the inner store has it; ``preflight_identifiers`` skips one without.
    ``unlink_parent`` is offered the same way, only over an
    [`UnlinkableConversationStore`][django_spec_agents.UnlinkableConversationStore].
    So is ``save_existing``, over a
    [`ConditionalConversationStore`][django_spec_agents.ConditionalConversationStore].
    ``list_by_ids`` and ``list_by_title`` are offered only over a
    [`SearchableConversationStore`][django_spec_agents.SearchableConversationStore],
    and the inner store is told the scope, so their ``limit`` counts this scope alone.
    A ``thread_id`` refused there or by a save is reported at the length the
    client sent, against the room the prefix leaves.

    The scope is invisible on the wire. Thread ids are echoed back to the client
    unchanged; only the storage key carries the prefix.

    **``:`` is reserved and a scope containing one is refused.** The prefix is
    the whole partition, so an ambiguous prefix is an ambiguous partition: with
    scopes ``admin`` and ``admin:readonly``, the readonly mount's thread keys to
    ``admin:readonly:t1``, which the admin mount's own prefix filter matches. It
    would list that thread as ``readonly:t1``, and load, rename and delete would
    all resolve there — silently, in both directions, since thread ids come from
    the client. Refused at construction rather than escaped at the key, because
    escaping would rewrite the storage key of every thread already saved.
    Scopes that merely share a prefix (``admin`` / ``administrators``) are
    unaffected: the separator ends the scope.
    """

    def __init__(self, inner: ConversationStore, *, scope: str) -> None:
        if ":" in scope:
            raise ValueError(
                f"scope {scope!r} contains ':', which separates the scope from the "
                "thread id in the storage key. A scope holding one can collide with "
                "another scope's threads; use a different separator."
            )
        self._inner = inner
        self._scope = scope
        # Offered only over a store that has it, so a scoped custom store never looks capable.
        if callable(getattr(inner, "check_identifiers", None)):
            offer(self, check_identifiers=self._check_identifiers)
        if callable(getattr(inner, "unlink_parent", None)):
            offer(self, unlink_parent=self._unlink_parent)
        if callable(getattr(inner, "save_existing", None)):
            offer(self, save_existing=self._save_existing)
        if offers_all(inner, "list_by_ids", "list_by_title"):
            offer(self, list_by_ids=self._list_by_ids, list_by_title=self._list_by_title)

    def _check_identifiers(self, **ids: str | None) -> None:
        thread_id = ids.get("thread_id")
        if thread_id is not None:
            ids["thread_id"] = self._key(thread_id)
        try:
            cast("Any", self._inner).check_identifiers(**ids)
        except IdentifierTooLongError as error:
            raise self._as_sent(error, thread_id) from error

    async def _unlink_parent(self, thread_id: str, *, request: HttpRequest) -> None:
        await cast("UnlinkableConversationStore", self._inner).unlink_parent(
            self._key(thread_id), request=request
        )

    async def _save_existing(
        self,
        conversation: Conversation,
        *,
        request: HttpRequest,
        unchanged_since: Conversation | None = None,
    ) -> bool:
        try:
            return await cast("ConditionalConversationStore", self._inner).save_existing(
                self._keyed(conversation),
                request=request,
                unchanged_since=None if unchanged_since is None else self._keyed(unchanged_since),
            )
        except IdentifierTooLongError as error:
            raise self._as_sent(error, conversation.thread_id) from error

    async def _list_by_ids(
        self, thread_ids: Iterable[str], *, request: HttpRequest
    ) -> ConversationMetaList:
        return self._own(
            await cast("SearchableConversationStore", self._inner).list_by_ids(
                [self._key(thread_id) for thread_id in thread_ids], request=request
            )
        )

    async def _list_by_title(
        self, text: str, *, request: HttpRequest, limit: int, thread_id_prefix: str = ""
    ) -> ConversationMetaList:
        return self._own(
            await cast("SearchableConversationStore", self._inner).list_by_title(
                text, request=request, limit=limit, thread_id_prefix=self._key(thread_id_prefix)
            )
        )

    def _as_sent(
        self, error: IdentifierTooLongError, thread_id: str | None
    ) -> IdentifierTooLongError:
        """``error`` counted against the id the client sent, when it is about ``thread_id``."""
        if thread_id is None or error.field != "thread_id" or error.limit is None:
            return error
        limit = error.limit - len(self._key(""))
        return IdentifierTooLongError(
            f"thread_id is {len(thread_id)} characters, over its {limit}-character limit "
            "in this scope",
            field="thread_id",
            length=len(thread_id),
            limit=limit,
        )

    def _key(self, thread_id: str) -> str:
        return f"{self._scope}:{thread_id}"

    def _keyed(self, conversation: Conversation) -> Conversation:
        return dataclasses.replace(conversation, thread_id=self._key(conversation.thread_id))

    def _unkey(self, thread_id: str) -> str:
        prefix = f"{self._scope}:"
        return thread_id[len(prefix) :] if thread_id.startswith(prefix) else thread_id

    def _own(self, metas: ConversationMetaList) -> ConversationMetaList:
        """This scope's rows of ``metas``, under the ids the client sent."""
        return [
            dataclasses.replace(meta, thread_id=self._unkey(meta.thread_id))
            for meta in metas
            if meta.thread_id.startswith(self._key(""))
        ]

    async def load(self, thread_id: str, *, request: HttpRequest) -> Conversation | None:
        conversation = await self._inner.load(self._key(thread_id), request=request)
        if conversation is None:
            return None
        # Hand back the id the client asked for, not the storage key.
        return dataclasses.replace(conversation, thread_id=self._unkey(conversation.thread_id))

    async def save(self, conversation: Conversation, *, request: HttpRequest) -> None:
        try:
            await self._inner.save(self._keyed(conversation), request=request)
        except IdentifierTooLongError as error:
            raise self._as_sent(error, conversation.thread_id) from error

    async def delete(self, thread_id: str, *, request: HttpRequest) -> None:
        await self._inner.delete(self._key(thread_id), request=request)

    async def list(self, *, request: HttpRequest, limit: int | None = None) -> ConversationMetaList:
        """This scope's threads only, with storage keys translated back.

        ``limit`` is applied by the inner store *before* this filter, so a busy
        sibling scope can crowd out rows. A store needing exact per-scope paging
        should partition at the query rather than by wrapping. ``list_by_title``
        has no such gap: its limit counts this scope's threads alone.
        """
        return self._own(await self._inner.list(request=request, limit=limit))

    async def exists(self, thread_id: str, *, request: HttpRequest) -> bool:
        return await self._inner.exists(self._key(thread_id), request=request)

    async def rename(self, thread_id: str, title: str, *, request: HttpRequest) -> None:
        await self._inner.rename(self._key(thread_id), title, request=request)


__all__ = ["ScopedConversationStore"]
