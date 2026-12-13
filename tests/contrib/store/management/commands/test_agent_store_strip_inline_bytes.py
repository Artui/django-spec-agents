from __future__ import annotations

import base64
from io import StringIO
from typing import Any

import pytest
from django.core.management import call_command

from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.contrib.store.models import StoredConversation, StoredMessage
from django_spec_agents.persistence.types.conversation import Conversation

pytestmark = pytest.mark.django_db

COMMAND = "agent_store_strip_inline_bytes"


def _inlined_pdf(size: int = 4096) -> dict[str, Any]:
    return {
        "type": "document",
        "source": {
            "type": "data",
            "value": base64.b64encode(b"%PDF-1.7" + b"\0" * size).decode(),
            "mime_type": "application/pdf",
        },
        "metadata": None,
    }


def _conversation(*messages: Any, thread_id: str = "t1") -> StoredConversation:
    DefaultConversationStore()._store(Conversation(thread_id, list(messages)), "7")
    return StoredConversation.objects.get(thread_id=thread_id)


def _stored(conversation: StoredConversation) -> list[Any]:
    fetched = DefaultConversationStore()._fetch(conversation.thread_id, "7")
    assert fetched is not None
    return fetched.messages


def _run(*args: str) -> str:
    out = StringIO()
    call_command(COMMAND, *args, stdout=out)
    return out.getvalue()


def test_removes_inlined_bytes_and_reports_what_it_reclaimed() -> None:
    conversation = _conversation({"id": "u1", "role": "user", "content": [_inlined_pdf()]})

    output = _run()

    assert _stored(conversation) == [{"id": "u1", "role": "user", "content": []}]
    assert output.startswith("Rewrote 1 conversation(s), reclaiming ")
    reclaimed = int(output.split("reclaiming ")[1].split(" ")[0])
    assert reclaimed > 4096


def test_preserves_message_ids_and_attachment_chips() -> None:
    conversation = _conversation(
        {
            "id": "u1",
            "role": "user",
            "content": "look at this",
            "attachments": [{"id": "a1", "name": "budget.pdf", "mime": "application/pdf"}],
        },
        {"id": "u2", "role": "user", "content": [_inlined_pdf()]},
    )

    _run()

    first, second = _stored(conversation)
    assert first["id"] == "u1"
    assert first["attachments"] == [{"id": "a1", "name": "budget.pdf", "mime": "application/pdf"}]
    assert second["id"] == "u2"


def test_leaves_a_conversation_with_no_inlined_bytes_untouched() -> None:
    conversation = _conversation({"id": "u1", "role": "user", "content": "book a flight"})

    output = _run()

    assert _stored(conversation) == [{"id": "u1", "role": "user", "content": "book a flight"}]
    assert "Rewrote 0 conversation(s), reclaiming 0 byte(s)." in output


def test_a_dry_run_reports_and_writes_nothing() -> None:
    conversation = _conversation({"id": "u1", "role": "user", "content": [_inlined_pdf()]})

    output = _run("--dry-run")

    assert _stored(conversation)[0]["content"][0]["type"] == "document"
    assert output.startswith("Would rewrite 1 conversation(s), reclaiming ")


def test_counts_a_conversation_once_however_many_of_its_messages_it_strips() -> None:
    _conversation(
        {"id": "u1", "role": "user", "content": [_inlined_pdf()]},
        {"id": "u2", "role": "user", "content": [_inlined_pdf()]},
    )

    assert _run().startswith("Rewrote 1 conversation(s), reclaiming ")


def test_the_next_save_of_a_stripped_thread_keeps_its_rows() -> None:
    conversation = _conversation({"id": "u1", "role": "user", "content": [_inlined_pdf()]})
    _run()
    kept = StoredMessage.objects.get().pk

    DefaultConversationStore()._store(
        Conversation("t1", [*_stored(conversation), {"id": "a1", "role": "assistant"}]), "7"
    )

    assert list(StoredMessage.objects.order_by("position").values_list("pk", flat=True))[0] == kept
