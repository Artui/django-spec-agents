from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from asgiref.sync import sync_to_async
from django.http import HttpRequest

from django_spec_agents.persistence.types.conversation import Conversation
from django_spec_agents.persistence.types.conversation_meta import (
    ConversationMeta,
    ConversationMetaList,
)
from django_spec_agents.persistence.utils import derive_preview, derive_title

_SESSION_KEY = "django_pydantic_agent_conversations"


class DjangoSessionConversationStore:
    """Conversation persistence in the Django session, needing no migration.

    Conversations are namespaced by ``thread_id`` inside the user's own session, so owner
    scoping is implicit. What is saved before the response starts is kept for as long as that
    session. **What is saved while a response streams is lost**: ``SessionMiddleware`` has
    saved the session by then. A chat that streams its answers needs a model-backed store, as
    does one kept across devices.
    """

    async def load(self, thread_id: str, *, request: HttpRequest) -> Conversation | None:
        return await sync_to_async(self._load)(thread_id, request)

    async def save(self, conversation: Conversation, *, request: HttpRequest) -> None:
        await sync_to_async(self._save)(conversation, request)

    async def delete(self, thread_id: str, *, request: HttpRequest) -> None:
        await sync_to_async(self._delete)(thread_id, request)

    async def list(self, *, request: HttpRequest, limit: int | None = None) -> ConversationMetaList:
        return await sync_to_async(self._list)(request, limit)

    async def exists(self, thread_id: str, *, request: HttpRequest) -> bool:
        return await sync_to_async(self._exists)(thread_id, request)

    async def rename(self, thread_id: str, title: str, *, request: HttpRequest) -> None:
        await sync_to_async(self._rename)(thread_id, title, request)

    def _load(self, thread_id: str, request: HttpRequest) -> Conversation | None:
        raw = request.session.get(_SESSION_KEY, {}).get(thread_id)
        if raw is None:
            return None
        return Conversation(
            thread_id=thread_id,
            messages=list(raw["messages"]),
            owner_id=raw.get("owner_id"),
        )

    def _save(self, conversation: Conversation, request: HttpRequest) -> None:
        store = request.session.get(_SESSION_KEY, {})
        renamed = store.get(conversation.thread_id, {}).get("title")
        store[conversation.thread_id] = {
            "messages": list(conversation.messages),
            "owner_id": conversation.owner_id,
            "updated_at": datetime.now(UTC).isoformat(),
            "title": renamed,
        }
        request.session[_SESSION_KEY] = store
        request.session.modified = True

    def _delete(self, thread_id: str, request: HttpRequest) -> None:
        store = request.session.get(_SESSION_KEY, {})
        if thread_id in store:
            del store[thread_id]
            request.session[_SESSION_KEY] = store
            request.session.modified = True

    def _list(self, request: HttpRequest, limit: int | None) -> ConversationMetaList:
        store = request.session.get(_SESSION_KEY, {})
        metas = [_meta(thread_id, raw) for thread_id, raw in store.items()]
        # Newest first, so a ``limit`` keeps the most recent threads.
        metas.sort(key=lambda m: (m.updated_at is not None, m.updated_at), reverse=True)
        return metas[:limit] if limit is not None else metas

    def _exists(self, thread_id: str, request: HttpRequest) -> bool:
        return thread_id in request.session.get(_SESSION_KEY, {})

    def _rename(self, thread_id: str, title: str, request: HttpRequest) -> None:
        store = request.session.get(_SESSION_KEY, {})
        if thread_id in store:
            store[thread_id]["title"] = title
            request.session[_SESSION_KEY] = store
            request.session.modified = True


def _meta(thread_id: str, raw: dict[str, Any]) -> ConversationMeta:
    messages = list(raw["messages"])
    return ConversationMeta(
        thread_id=thread_id,
        # An explicit rename (stored "title") wins over the derived title.
        title=raw.get("title") or derive_title(messages),
        updated_at=_parse_iso(raw.get("updated_at")),
        preview=derive_preview(messages),
        owner_id=raw.get("owner_id"),
    )


def _parse_iso(value: Any) -> datetime | None:
    """Parse a stored ISO timestamp; ``None`` for entries saved before tracking."""
    return datetime.fromisoformat(value) if value else None


__all__ = ["DjangoSessionConversationStore"]
