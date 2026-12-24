from __future__ import annotations

from collections.abc import Iterable
from typing import Protocol, runtime_checkable

from django.http import HttpRequest

from django_spec_agents.persistence.types.conversation_meta import ConversationMetaList
from django_spec_agents.persistence.types.conversation_store import ConversationStore


@runtime_checkable
class SearchableConversationStore(ConversationStore, Protocol):
    """A conversation store that can look threads up without listing them all.

    A [`ConversationStore`][django_spec_agents.ConversationStore] with two more
    reads, for a host that shows the titles of a few threads or searches titles as
    a person types. Optional: a store written against ``ConversationStore`` alone
    stays one, and a caller checks
    ``callable(getattr(store, "list_by_title", None))`` first, reading the method
    itself, since a proxy that forwards with ``__getattr__`` fails ``isinstance`` on
    Python 3.12 and later.
    [`DefaultConversationStore`][django_spec_agents.contrib.store.default_conversation_store.DefaultConversationStore]
    is one, and so is a
    [`ScopedConversationStore`][django_spec_agents.ScopedConversationStore] over
    one.

    Both reads are owner-scoped like every other method, and answer metadata alone,
    the newest first, as ``list`` does.
    """

    async def list_by_ids(
        self, thread_ids: Iterable[str], *, request: HttpRequest
    ) -> ConversationMetaList:
        """The owner's threads among ``thread_ids``, each once.

        An id the store does not know, or another owner's, is left out, and nothing says
        which it was. No ids answer an empty list. The order is not that of ``thread_ids``,
        so match a row by its ``thread_id``.
        """
        ...

    async def list_by_title(
        self, text: str, *, request: HttpRequest, limit: int, thread_id_prefix: str = ""
    ) -> ConversationMetaList:
        """The owner's threads whose title contains ``text``, at most ``limit`` of them.

        ``text`` is matched as it is, spaces included, with no wildcards and ignoring case as
        far as the store can. An empty one matches every title, so it answers the newest
        threads. A ``limit`` below one answers an empty list.

        ``thread_id_prefix`` keeps only threads whose id starts with it, case included, and is
        applied before ``limit``: it is how a ``ScopedConversationStore`` names its scope.
        """
        ...


__all__ = ["SearchableConversationStore"]
