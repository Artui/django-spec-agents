from __future__ import annotations

import base64
from io import StringIO
from typing import Any

import pytest
from django.core.management import call_command
from pydantic_ai import BinaryContent, DocumentUrl, ImageUrl
from pydantic_ai.messages import FilePart, ModelResponse, UserPromptPart

from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.contrib.store.models import StoredConversation, StoredMessage
from django_spec_agents.contrib.store.utils import message_digest
from django_spec_agents.persistence.types.conversation import Conversation
from tests.contrib.store.enqueued_activities import enqueued_activities, replayed
from tests.contrib.store.preserved_files import PNG, preserved_thread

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


_ASKED = {"id": "u1", "role": "user", "content": "send it"}


def _sent_files() -> list[dict[str, Any]]:
    """One activity holding every kind of inline file, a text and two files by URL."""
    return enqueued_activities(
        (
            "see attached",
            BinaryContent(b"%PDF" * 512, media_type="application/pdf"),
            BinaryContent(b"\x89PNG" * 512, media_type="image/png"),
            BinaryContent(b"ID3" * 512, media_type="audio/mpeg"),
            BinaryContent(b"mp4" * 512, media_type="video/mp4"),
            ImageUrl("https://example.test/a.png"),
            DocumentUrl("https://example.test/a.pdf"),
        )
    )


def _digests_match() -> bool:
    return all(row.digest == message_digest(row.body) for row in StoredMessage.objects.all())


def test_strips_the_files_an_enqueued_delivery_stored_and_keeps_the_rest() -> None:
    [activity] = _sent_files()
    conversation = _conversation(_ASKED, activity)

    output = _run()

    [_, stored] = _stored(conversation)
    [delivered] = stored["content"]["messages"]
    assert [part["type"] for part in delivered["content"]] == ["text", "image", "document"]
    assert [part.get("text") or part["source"]["value"] for part in delivered["content"]] == [
        "see attached",
        "https://example.test/a.png",
        "https://example.test/a.pdf",
    ]
    assert stored["id"] == activity["id"]
    assert delivered["id"] == activity["content"]["messages"][0]["id"]
    assert output.startswith("Rewrote 1 conversation(s), reclaiming ")
    assert int(output.split("reclaiming ")[1].split(" ")[0]) > 4 * 512 * 4 // 3
    assert _digests_match()
    kept = replayed(_stored(conversation))[1].parts[0]
    assert isinstance(kept, UserPromptPart)
    assert [type(item) for item in kept.content] == [str, ImageUrl, DocumentUrl]
    assert _run().startswith("Rewrote 0 conversation(s), reclaiming 0 byte(s).")


def test_a_dry_run_reports_an_enqueued_files_bytes_and_writes_nothing() -> None:
    conversation = _conversation(_ASKED, *_sent_files())
    before = list(StoredMessage.objects.order_by("pk").values_list("body", "digest"))

    output = _run("--dry-run")

    assert list(StoredMessage.objects.order_by("pk").values_list("body", "digest")) == before
    assert _stored(conversation) == [body for body, _ in before]
    assert output.startswith("Would rewrite 1 conversation(s), reclaiming ")
    assert int(output.split("reclaiming ")[1].split(" ")[0]) > 4 * 512 * 4 // 3


def test_keeps_the_row_of_a_delivery_that_was_only_a_file() -> None:
    [activity] = enqueued_activities((BinaryContent(b"%PDF" * 512, media_type="application/pdf"),))
    conversation = _conversation(_ASKED, activity)

    _run()

    assert StoredMessage.objects.count() == 2
    [_, stored] = _stored(conversation)
    assert stored["id"] == activity["id"]
    [delivered] = stored["content"]["messages"]
    assert delivered["content"] == []
    assert _digests_match()
    assert [message.parts[0].content for message in replayed(_stored(conversation))] == ["send it"]
    assert _run().startswith("Rewrote 0 conversation(s), reclaiming 0 byte(s).")


_FILE = "pydantic_ai_file"
_STRIPPED = "django_spec_agents_stripped_file"
_KEPT = "Rewrote 0 conversation(s), reclaiming 0 byte(s).\n"


def _file_urls(messages: list[Any]) -> list[str]:
    return [m["content"]["url"] for m in messages if m.get("activityType") == _FILE]


def _loaded_files(messages: list[Any]) -> list[bytes]:
    loaded = replayed(messages, preserve_file_data=True)
    return [
        part.content.data
        for message in loaded
        if isinstance(message, ModelResponse)
        for part in message.parts
        if isinstance(part, FilePart)
    ]


def test_leaves_a_preserved_file_alone_and_counts_it() -> None:
    thread = preserved_thread()
    conversation = _conversation(*thread)

    output = _run()

    assert _stored(conversation) == thread
    assert output.startswith(_KEPT)
    assert output.splitlines()[1].startswith("Left 1 preserved file(s) in place")
    assert "--include-preserved" in output
    assert _loaded_files(_stored(conversation)) == [PNG.data]


def test_include_preserved_strips_the_file_to_a_record_and_keeps_the_thread() -> None:
    thread = preserved_thread()
    conversation = _conversation(*thread)

    output = _run("--include-preserved")

    stored = _stored(conversation)
    assert [m["id"] for m in stored] == [m["id"] for m in thread]
    assert _file_urls(stored) == []
    assert [m for i, m in enumerate(stored) if i != 2] == [
        m for i, m in enumerate(thread) if i != 2
    ]
    assert {k: v for k, v in stored[2].items() if k not in ("content", "activityType")} == {
        k: v for k, v in thread[2].items() if k not in ("content", "activityType")
    }
    assert stored[2]["activityType"] == _STRIPPED
    assert stored[2]["content"] == {"media_type": "image/png"}
    assert output.startswith("Rewrote 1 conversation(s), reclaiming ")
    assert int(output.split("reclaiming ")[1].split(" ")[0]) > 512 * 4 * 4 // 3
    assert output.splitlines()[1] == "Stripped 1 preserved file(s)."
    assert _digests_match()
    assert _loaded_files(stored) == []
    assert [type(m).__name__ for m in replayed(stored, preserve_file_data=True)] == [
        "ModelRequest",
        "ModelResponse",
    ]
    assert _run("--include-preserved") == _KEPT


@pytest.mark.parametrize("flags", [(), ("--include-preserved",)], ids=["without", "with"])
def test_a_dry_run_writes_nothing_with_or_without_the_option(flags: tuple[str, ...]) -> None:
    _conversation(*preserved_thread())
    before = list(StoredMessage.objects.order_by("pk").values_list("body", "digest"))

    output = _run("--dry-run", *flags)

    assert list(StoredMessage.objects.order_by("pk").values_list("body", "digest")) == before
    lines = output.splitlines()
    assert lines[0].startswith("Would rewrite " + ("1" if flags else "0") + " conversation(s)")
    assert lines[1].startswith("Would strip 1 preserved" if flags else "Left 1 preserved")


@pytest.mark.parametrize("flags", [(), ("--include-preserved",)], ids=["without", "with"])
def test_a_preserved_file_given_by_http_url_holds_no_bytes(flags: tuple[str, ...]) -> None:
    thread = preserved_thread()
    thread[2]["content"]["url"] = "https://example.test/a.png"
    conversation = _conversation(*thread)

    output = _run(*flags)

    assert _stored(conversation) == thread
    assert output == _KEPT


def test_strips_an_inline_part_either_way_and_a_preserved_file_only_on_request() -> None:
    thread = preserved_thread()
    thread.insert(1, {"id": "u2", "role": "user", "content": [_inlined_pdf()]})
    conversation = _conversation(*thread)

    output = _run()

    stored = _stored(conversation)
    assert stored[1] == {"id": "u2", "role": "user", "content": []}
    assert _file_urls(stored) == _file_urls(thread)
    assert output.startswith("Rewrote 1 conversation(s)")
    assert output.splitlines()[1].startswith("Left 1 preserved file(s)")

    output = _run("--include-preserved")

    assert _file_urls(_stored(conversation)) == []
    assert _stored(conversation)[3]["activityType"] == _STRIPPED
    assert output.startswith("Rewrote 1 conversation(s)")
    assert _digests_match()
    assert _run("--include-preserved") == _KEPT


def _enqueued_file() -> dict[str, Any]:
    history = ModelResponse(parts=[FilePart(PNG)])
    [activity] = enqueued_activities((history, "then"), preserve_file_data=True)
    return activity


@pytest.mark.parametrize("flags", [(), ("--include-preserved",)], ids=["without", "with"])
def test_a_preserved_file_among_the_delivered_messages_follows_the_option(
    flags: tuple[str, ...],
) -> None:
    activity = _enqueued_file()
    conversation = _conversation(_ASKED, activity)

    output = _run(*flags)

    [_, stored] = _stored(conversation)
    [file, text] = stored["content"]["messages"]
    assert text == activity["content"]["messages"][1]
    assert stored["id"] == activity["id"]
    assert file["id"] == activity["content"]["messages"][0]["id"]
    if flags:
        assert file["activityType"] == _STRIPPED
        assert file["content"] == {"media_type": "image/png"}
        assert output.splitlines()[1] == "Stripped 1 preserved file(s)."
        loaded = replayed(_stored(conversation), preserve_file_data=True)
        assert _loaded_files(_stored(conversation)) == []
        assert [type(m).__name__ for m in loaded] == ["ModelRequest", "ModelRequest"]
        assert len(replayed([_ASKED, activity], preserve_file_data=True)) == 3
    else:
        assert file == activity["content"]["messages"][0]
        assert output.startswith(_KEPT)
        assert output.splitlines()[1].startswith("Left 1 preserved file(s)")
    assert _digests_match()
