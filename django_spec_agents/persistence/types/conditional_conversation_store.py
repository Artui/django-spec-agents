from __future__ import annotations

from typing import Protocol, runtime_checkable

from django.http import HttpRequest

from django_spec_agents.persistence.types.conversation import Conversation
from django_spec_agents.persistence.types.conversation_store import ConversationStore


@runtime_checkable
class ConditionalConversationStore(ConversationStore, Protocol):
    """A conversation store that can save a thread only if it still exists, or is unchanged.

    A [`ConversationStore`][django_spec_agents.ConversationStore] with one more method.
    Optional: a store written against ``ConversationStore`` alone stays one, and a caller
    checks ``callable(getattr(store, "save_existing", None))`` before it calls
    ``save_existing``. It reads the method itself, since a proxy that forwards with
    ``__getattr__`` fails ``isinstance`` on Python 3.12 and later.
    [`DefaultConversationStore`][django_spec_agents.contrib.store.default_conversation_store.DefaultConversationStore]
    is one, and so is a
    [`ScopedConversationStore`][django_spec_agents.ScopedConversationStore] over one.
    """

    async def save_existing(
        self,
        conversation: Conversation,
        *,
        request: HttpRequest,
        unchanged_since: Conversation | None = None,
    ) -> bool:
        """Save as ``save`` does if the owner's thread exists; whether it was written.

        ``save`` makes a deleted thread anew, and this does not. ``False`` means that nothing
        was written: the thread is gone, was never there, or is another owner's.

        ``unchanged_since`` is the conversation as the caller loaded it. Given one, this also
        answers ``False`` unless the stored messages are still the ones it holds, so of two
        callers that loaded the same thread and add to it, one writes and the other is told.
        Only messages are compared: a rename or an unlink in between is no change, and nor is
        a save of the same messages.

        The condition and the write are one step. No other write comes between them.

        Save without ``parent`` and ``lineage``, which leaves the stored ones alone: the ones
        in ``unchanged_since`` would undo an unlink made since it was loaded.
        """
        ...


__all__ = ["ConditionalConversationStore"]
