from __future__ import annotations

import hashlib
from io import BytesIO

import pytest
from django.core.files.base import ContentFile, File
from django.core.files.storage import default_storage
from django.test import override_settings

from django_spec_agents.contrib.store.models import (
    StoredAttachment,
    StoredConversation,
    StoredMemory,
)
from django_spec_agents.contrib.store.utils import (
    check_column_widths,
    delete_attachments,
    hash_file,
    preview_attachment_deletion,
    unreferenced_attachments,
)
from django_spec_agents.persistence.identifier_too_long_error import IdentifierTooLongError
from tests.contrib.store.reads_elsewhere import ReadsElsewhere
from tests.contrib.store.rows import at_limit, refusal, too_long

pytestmark = pytest.mark.django_db


class _CountingFile(File):
    """A file that records how many reads its chunking did, and how large."""

    def __init__(self, content: bytes) -> None:
        super().__init__(BytesIO(content), name="counted.bin")
        self.reads: list[int] = []

    def read(self, num_bytes: int | None = None) -> bytes:
        data = super().read(num_bytes)
        self.reads.append(len(data))
        return data


def _attachment(
    attachment_id: str,
    *,
    owner_id: str = "7",
    content: bytes = b"hello",
    size: int | None = None,
    stored_name: str | None = None,
) -> StoredAttachment:
    """A saved attachment row, writing bytes only when it needs its own blob."""
    row = StoredAttachment(
        attachment_id=attachment_id,
        owner_id=owner_id,
        name=f"{attachment_id}.txt",
        size=len(content) if size is None else size,
        sha256=hashlib.sha256(content).hexdigest(),
    )
    if stored_name is None:
        row.file.save(attachment_id, ContentFile(content), save=False)
    else:
        row.file = stored_name
    row.save()
    return row


@pytest.mark.parametrize("content", [b"hello", b""], ids=["small", "empty"])
def test_hash_file_matches_hashlib(content: bytes) -> None:
    assert hash_file(ContentFile(content)) == hashlib.sha256(content).hexdigest()


def test_hash_file_reads_a_large_file_in_chunks() -> None:
    content = bytes(range(256)) * 1024
    handle = _CountingFile(content)

    assert hash_file(handle) == hashlib.sha256(content).hexdigest()
    # Four full chunks and the empty read that ends the loop — never the file as one 256 KiB string.
    assert len(handle.reads) > 1
    assert max(handle.reads) == 64 * 1024


def test_unreferenced_attachments_excludes_linked_rows() -> None:
    linked = _attachment("a1")
    loose = _attachment("a2", content=b"other")
    conversation = StoredConversation.objects.create(thread_id="t1", owner_id="7")
    conversation.attachments.add(linked)

    found = unreferenced_attachments(StoredAttachment.objects.all())
    assert [row.attachment_id for row in found] == [loose.attachment_id]


def test_delete_attachments_removes_row_and_blob() -> None:
    row = _attachment("a1")
    stored_name = row.file.name

    result = delete_attachments([row])

    assert (result.rows, result.blobs, result.bytes_freed) == (1, 1, 5)
    assert not StoredAttachment.objects.exists()
    assert not default_storage.exists(stored_name)


def test_delete_attachments_keeps_a_blob_another_row_shares() -> None:
    first = _attachment("a1")
    _attachment("a2", stored_name=first.file.name)

    result = delete_attachments([first])

    assert (result.rows, result.blobs, result.bytes_freed) == (1, 0, 0)
    assert default_storage.exists(first.file.name)


def test_delete_attachments_checks_and_deletes_on_the_database_it_writes() -> None:
    lone, shared = _attachment("a1"), _attachment("a2")
    twin = StoredAttachment.objects.create(attachment_id="a3", owner_id="7", file=shared.file.name)
    # As rows read from a replica are: Django writes back where one was read, unless told.
    lone._state.db = shared._state.db = "elsewhere"
    lone_name, shared_name = lone.file.name, shared.file.name

    with override_settings(DATABASE_ROUTERS=[ReadsElsewhere()]):
        result = delete_attachments([lone, shared])

    assert (result.rows, result.blobs) == (2, 1)
    assert list(StoredAttachment.objects.values_list("pk", flat=True)) == [twin.pk]
    assert not default_storage.exists(lone_name)
    assert default_storage.exists(shared_name)


def test_delete_attachments_ignores_a_row_with_no_stored_file() -> None:
    row = StoredAttachment.objects.create(attachment_id="a1", owner_id="7", size=5)

    result = delete_attachments([row])

    assert (result.rows, result.blobs, result.bytes_freed) == (1, 0, 0)


def test_preview_reports_what_deleting_would_free() -> None:
    rows = [_attachment("a1"), _attachment("a2", content=b"other bytes")]
    assert preview_attachment_deletion(rows) == delete_attachments(rows)


def test_preview_counts_a_shared_blob_once() -> None:
    first = _attachment("a1")
    second = _attachment("a2", stored_name=first.file.name)

    result = preview_attachment_deletion([first, second])

    assert (result.rows, result.blobs, result.bytes_freed) == (2, 1, 5)


def test_preview_keeps_a_blob_a_row_outside_the_set_holds() -> None:
    first = _attachment("a1")
    _attachment("a2", stored_name=first.file.name)

    result = preview_attachment_deletion([first])

    assert (result.rows, result.blobs, result.bytes_freed) == (1, 0, 0)


def test_preview_ignores_a_row_with_no_stored_file() -> None:
    row = StoredAttachment.objects.create(attachment_id="a1", owner_id="7", size=5)

    result = preview_attachment_deletion([row])

    assert (result.rows, result.blobs, result.bytes_freed) == (1, 0, 0)


def test_preview_of_nothing() -> None:
    assert preview_attachment_deletion([]).rows == 0


@pytest.mark.parametrize("field", ["owner_id", "thread_id"])
def test_check_column_widths_refuses_a_value_one_past_the_column(field: str) -> None:
    with pytest.raises(IdentifierTooLongError, match=refusal(StoredConversation, field)):
        check_column_widths(StoredConversation, **{field: too_long(StoredConversation, field)})


def test_check_column_widths_accepts_a_value_at_the_column_width_and_skips_none() -> None:
    check_column_widths(
        StoredConversation, owner_id=None, thread_id=at_limit(StoredConversation, "thread_id")
    )


def test_check_column_widths_reads_the_limit_from_the_model_field() -> None:
    check_column_widths(StoredMemory, path=at_limit(StoredMemory, "path"))
    with pytest.raises(IdentifierTooLongError, match=refusal(StoredMemory, "path")):
        check_column_widths(StoredMemory, path=too_long(StoredMemory, "path"))


def test_check_column_widths_sets_what_it_refused_on_the_error() -> None:
    with pytest.raises(IdentifierTooLongError) as caught:
        check_column_widths(StoredMemory, path=too_long(StoredMemory, "path"))

    assert (caught.value.field, caught.value.length, caught.value.limit) == ("path", 501, 500)
