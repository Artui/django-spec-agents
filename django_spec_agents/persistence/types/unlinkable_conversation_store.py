from __future__ import annotations

from typing import Protocol, runtime_checkable

from django.http import HttpRequest

from django_spec_agents.persistence.types.conversation_store import ConversationStore


@runtime_checkable
class UnlinkableConversationStore(ConversationStore, Protocol):
    """A conversation store that can clear a thread's parent link.

    A [`ConversationStore`][django_spec_agents.ConversationStore] with one more
    method. Optional: a store written against ``ConversationStore`` alone stays
    one, and a transport checks ``callable(getattr(store, "unlink_parent", None))``
    before it calls ``unlink_parent``. It reads the method itself, since a proxy that
    forwards with ``__getattr__`` fails ``isinstance`` on Python 3.12 and later.
    [`DefaultConversationStore`][django_spec_agents.contrib.store.default_conversation_store.DefaultConversationStore]
    is one, and so is a
    [`ScopedConversationStore`][django_spec_agents.ScopedConversationStore] over
    one.
    """

    async def unlink_parent(self, thread_id: str, *, request: HttpRequest) -> None:
        """Clear the owner's thread's ``parent`` and ``lineage``, leaving an ordinary thread.

        Keep a ``lineage`` that has a ``chain``: without it the thread's next run would act as
        the person alone, not as the named agent working for them.

        Owner-scoped like every other method: a missing thread, or another
        owner's, is left alone. Saving the thread again with a ``parent`` links it
        again, so a caller unlinks a child once its run has ended.
        """
        ...


__all__ = ["UnlinkableConversationStore"]
