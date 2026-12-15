from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from django_spec_agents.contrib.store.enqueued_deliveries import enqueued_deliveries
from django_spec_agents.contrib.store.holds_preserved_bytes import holds_preserved_bytes
from django_spec_agents.contrib.store.types.stripped_file_activity_type import (
    STRIPPED_FILE_ACTIVITY_TYPE,
)

# Content-part types that can carry a file. One of these holds bytes only when
# its source is inline data; a source pointing at a URL costs the row nothing.
_FILE_PART_TYPES = frozenset({"audio", "document", "image", "video"})


def strip_inline_binary_parts(
    messages: Any, *, include_preserved: bool = False
) -> tuple[Any, bool]:
    """Rebuild ``messages`` without any inline file bytes, and say if it changed.

    A transport that inlines an attachment for the model serialises the file into
    the message list as base64, which persisted turns a 2.6 MB PDF into roughly
    3.5 MB of text in one row, shipped to the browser on every load.

    The edit is **structural**: the list is walked as plain JSON and only the
    offending parts are dropped. Nothing is round-tripped through a message type,
    because validating and re-dumping is what would silently discard the fields
    this must not lose — every message's ``id``, and the non-standard
    ``attachments`` array that both renders the chips and drives attachment
    reconciliation.

    A message whose parts were all bytes keeps its place with an empty
    ``content`` list, since dropping it would take its id too.

    A file a tool queued with ``ctx.enqueue`` is stored one level down, in an
    activity message of type ``pydantic_ai_enqueued_messages`` whose ``content``
    mapping holds the delivered messages under ``messages``. Those are stripped the
    same way, and the messages of no other activity type are touched. A delivered
    message that was only a file is kept with an empty ``content`` list, so the
    activity survives with what is left and still loads and replays. ``django-ag-ui``
    drops such a message, and the activity when nothing is left, from the rows it
    writes; this never deletes a row.

    A file the project asked pydantic-ai's AG-UI adapter to keep (``preserve_file_data``) is
    stored as an activity message of type ``pydantic_ai_file``, at the top level or among
    the delivered messages above, whose ``content["url"]`` is a base64 ``data:`` URL. It is
    left alone unless ``include_preserved`` is true, because the project asked to keep it.
    With it, the activity stays with its ``id`` and its place as a record. Its type becomes
    ``django_spec_agents_stripped_file`` and its content loses the ``url`` and keeps every
    other field. The adapter does not know that type, so it loads nothing of the file and the
    model never sees it; a frontend that draws ``pydantic_ai_file`` stops drawing it. A URL
    that is not a base64 ``data:`` URL holds nothing and is never touched. There is no way
    back: the bytes are gone from the row.

    Args:
        messages: The stored messages, as plain JSON.
        include_preserved: Also empty the bytes of the ``pydantic_ai_file`` activities.

    Returns:
        The rebuilt messages and whether anything was removed, so a caller can
        leave untouched rows untouched. A non-list ``messages`` is handed back
        unchanged: the column is JSON, and a row written by something other than
        this store is left alone.
    """
    if not isinstance(messages, list):
        return messages, False
    rebuilt = [_without_inline_files(message, include_preserved) for message in messages]
    changed = any(new is not old for new, old in zip(rebuilt, messages, strict=True))
    return rebuilt, changed


def _without_inline_files(message: Any, include_preserved: bool) -> Any:
    """``message`` itself when nothing in it holds bytes, else a copy without them."""
    deliveries = enqueued_deliveries(message)
    if deliveries is None:
        return _without_inline_bytes(message, include_preserved)
    kept = [_without_inline_bytes(delivery, include_preserved) for delivery in deliveries]
    if all(new is old for new, old in zip(kept, deliveries, strict=True)):
        return message
    return {**message, "content": {**message["content"], "messages": kept}}


def _without_inline_bytes(message: Any, include_preserved: bool) -> Any:
    """``message``, or a copy without its inline parts, or a preserved file's URL."""
    if include_preserved and holds_preserved_bytes(message):
        content = {key: value for key, value in message["content"].items() if key != "url"}
        return {**message, "activityType": STRIPPED_FILE_ACTIVITY_TYPE, "content": content}
    return _without_inline_parts(message)


def _without_inline_parts(message: Any) -> Any:
    """``message`` itself, or a copy with the bytes-carrying parts of its content list gone."""
    content = message.get("content") if isinstance(message, Mapping) else None
    if not isinstance(content, list):
        return message
    kept = [part for part in content if not _is_inline_binary(part)]
    return message if len(kept) == len(content) else {**message, "content": kept}


def _is_inline_binary(part: Any) -> bool:
    """True for a content part that carries file bytes inline."""
    if not isinstance(part, Mapping) or part.get("type") not in _FILE_PART_TYPES:
        return False
    source = part.get("source")
    return isinstance(source, Mapping) and source.get("type") == "data"


__all__ = ["strip_inline_binary_parts"]
