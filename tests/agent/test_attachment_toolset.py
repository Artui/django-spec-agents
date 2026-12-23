from __future__ import annotations

import asyncio
import gc
import io
import threading
from typing import Any, cast

import pytest
from asgiref.sync import sync_to_async
from django.core.files.storage import default_storage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.http import HttpRequest
from django.test import RequestFactory
from pydantic_ai.messages import BinaryContent, ToolReturn

from django_spec_agents.agent.attachment_toolset import build_attachment_toolset
from django_spec_agents.agent.types.attachment_inline_config import AttachmentInlineConfig
from django_spec_agents.contrib.store.default_attachment_store import DefaultAttachmentStore
from django_spec_agents.contrib.store.models import StoredAttachment
from django_spec_agents.persistence.types.attachment_ref import AttachmentRef
from django_spec_agents.persistence.types.opened_attachment import OpenedAttachment
from tests.request_helpers import authed_request


class _FakeStore:
    def __init__(self, opened: OpenedAttachment | None) -> None:
        self.opened = opened
        self.opened_ids: list[str] = []

    async def open(self, attachment_id: str, *, request: HttpRequest) -> OpenedAttachment | None:
        self.opened_ids.append(attachment_id)
        return self.opened


def _read_attachment(
    store: Any, request: HttpRequest, *, inline: AttachmentInlineConfig | None = None
) -> Any:
    toolset = build_attachment_toolset(store, request, inline=inline)
    assert toolset.id == "django-spec-agents-attachments"
    return toolset.tools["read_attachment"].function


def _opened(mime: str, content: bytes, *, name: str = "f", size: int = 3) -> OpenedAttachment:
    return OpenedAttachment(
        ref=AttachmentRef(id="a1", name=name, mime=mime, size=size), content=io.BytesIO(content)
    )


_WHAT_THE_MODEL_READS = """\
Read a file the user attached to this conversation.

Pass the ``id`` from an attachment chip on the user's message. A textual
file comes back as its text. A binary file whose type can be read —
a PDF or an image — comes back as attached file content, so read it
directly rather than asking the user to send it again. A file that is
too large, or of a type that cannot be read, comes back as a short note
giving its name, type and size.

**Attached file content lasts for the run that asked for it.** A run that
continues after an approval or an answer is a later run, as is the one for
the user's next message. Whether the content survives into it depends on
how the caller stores history, and under some transports it does not. So
if you read a file and can no longer see its contents, call this again with
the same id rather than saying you cannot see it — the file is still there."""


async def test_the_tool_says_to_the_model_what_it_always_has() -> None:
    # A deployed agent's prompt is written against this text.
    toolset = build_attachment_toolset(_FakeStore(None), RequestFactory().get("/"))

    tool = toolset.tools["read_attachment"]

    assert tool.description == _WHAT_THE_MODEL_READS
    assert tool.function_schema.json_schema["required"] == ["attachment_id"]


async def test_reads_textual_attachment_as_text() -> None:
    request = RequestFactory().get("/")
    store = _FakeStore(_opened("text/plain", b"hello world"))
    read = _read_attachment(store, request)
    assert await read("a1") == "hello world"
    assert store.opened_ids == ["a1"]


async def test_reads_non_text_mime_as_a_manifest() -> None:
    # A PNG declared as a generic byte stream: an unlisted type is described, not attached.
    store = _FakeStore(
        _opened("application/octet-stream", b"\x89PNG\r\n", name="logo.png", size=60)
    )
    read = _read_attachment(store, RequestFactory().get("/"))
    assert await read("a1") == (
        "[logo.png] is a application/octet-stream file (60 bytes); "
        "its content is not text and was not inlined."
    )


async def test_textual_mime_but_undecodable_bytes_is_a_manifest() -> None:
    # ``text/plain`` content type, but the bytes aren't valid UTF-8.
    store = _FakeStore(_opened("text/plain", b"\xff\xfe", name="bad.txt", size=2))
    read = _read_attachment(store, RequestFactory().get("/"))
    assert await read("a1") == (
        "[bad.txt] is a text/plain file (2 bytes); its content is not text and was not inlined."
    )


async def test_the_undecodable_note_reports_the_bytes_read_not_the_declared_size() -> None:
    store = _FakeStore(_opened("text/plain", b"\xff\xfe", name="bad.txt", size=20))
    read = _read_attachment(store, RequestFactory().get("/"))
    assert await read("a1") == (
        "[bad.txt] is a text/plain file (2 bytes); its content is not text and was not inlined."
    )


async def test_missing_attachment_reports_clearly() -> None:
    store = _FakeStore(None)
    read = _read_attachment(store, RequestFactory().get("/"))
    assert await read("ghost") == "No attachment with id 'ghost' is available."


async def test_empty_mime_renders_as_binary() -> None:
    store = _FakeStore(_opened("", b"\x00\x01", name="blob", size=2))
    read = _read_attachment(store, RequestFactory().get("/"))
    assert "binary" in await read("a1")


async def test_inlineable_pdf_comes_back_as_binary_content() -> None:
    pdf = b"%PDF-1.4 budget"
    store = _FakeStore(_opened("application/pdf", pdf, name="budget.pdf", size=len(pdf)))
    read = _read_attachment(store, RequestFactory().get("/"), inline=AttachmentInlineConfig())
    result = await read("a1")
    assert isinstance(result, ToolReturn)
    assert "budget.pdf" in result.return_value
    assert result.content == [BinaryContent(data=pdf, media_type="application/pdf")]


async def test_inlineable_image_comes_back_as_binary_content() -> None:
    png = b"\x89PNG\r\n\x1a\n"
    store = _FakeStore(_opened("image/png", png, name="logo.png", size=len(png)))
    read = _read_attachment(store, RequestFactory().get("/"), inline=AttachmentInlineConfig())
    result = await read("a1")
    assert isinstance(result, ToolReturn)
    assert "logo.png" in result.return_value
    assert result.content == [BinaryContent(data=png, media_type="image/png")]


async def test_oversized_inlineable_file_falls_back_to_a_note() -> None:
    store = _FakeStore(_opened("application/pdf", b"%PDF-1.4", name="huge.pdf", size=8))
    read = _read_attachment(
        store, RequestFactory().get("/"), inline=AttachmentInlineConfig(max_bytes=1)
    )
    assert await read("a1") == (
        "[huge.pdf] is a application/pdf file (8 bytes), over the 1-byte limit for "
        "attaching a file's contents; it was described rather than attached."
    )


async def test_binary_type_outside_the_allowlist_is_not_inlined() -> None:
    store = _FakeStore(_opened("application/zip", b"PK\x03\x04", name="bundle.zip", size=4))
    read = _read_attachment(store, RequestFactory().get("/"), inline=AttachmentInlineConfig())
    assert await read("a1") == (
        "[bundle.zip] is a application/zip file (4 bytes); "
        "its content is not text and was not inlined."
    )


async def test_inlining_can_be_switched_off_entirely() -> None:
    store = _FakeStore(_opened("application/pdf", b"%PDF-1.4", name="budget.pdf", size=8))
    read = _read_attachment(
        store, RequestFactory().get("/"), inline=AttachmentInlineConfig(media_types=frozenset())
    )
    assert await read("a1") == (
        "[budget.pdf] is a application/pdf file (8 bytes); "
        "its content is not text and was not inlined."
    )


async def test_the_default_config_is_used_when_none_is_passed() -> None:
    store = _FakeStore(_opened("application/pdf", b"%PDF-1.4", name="budget.pdf", size=8))
    toolset = build_attachment_toolset(store, RequestFactory().get("/"))
    read = toolset.tools["read_attachment"].function
    assert isinstance(await read("a1"), ToolReturn)


async def test_a_zero_byte_inlineable_file_is_still_inlined() -> None:
    store = _FakeStore(_opened("application/pdf", b"", name="empty.pdf", size=0))
    read = _read_attachment(
        store, RequestFactory().get("/"), inline=AttachmentInlineConfig(max_bytes=0)
    )
    result = await read("a1")
    assert isinstance(result, ToolReturn)
    assert result.content == [BinaryContent(data=b"", media_type="application/pdf")]


@pytest.mark.django_db(transaction=True)
async def test_a_row_whose_blob_is_gone_reaches_the_graceful_branch() -> None:
    """End to end, because the two halves are what used to disagree."""
    store = DefaultAttachmentStore()
    ref = await sync_to_async(store._save)(
        SimpleUploadedFile("notes.txt", b"hello", content_type="text/plain"), "7"
    )
    row = await StoredAttachment.objects.aget(attachment_id=ref.id)
    await sync_to_async(default_storage.delete)(row.file.name)

    request = authed_request()
    read = _read_attachment(store, request)

    assert await read(ref.id) == f"No attachment with id {ref.id!r} is available."


@pytest.mark.django_db
async def test_a_text_file_over_the_cap_is_described_rather_than_returned() -> None:
    """The cap bounds one request, and a decoded file costs what an inlined one does."""
    inline = AttachmentInlineConfig(max_bytes=1024)
    store = _FakeStore(_opened("text/csv", b"a," * 2048, name="rows.csv", size=9999))
    read = _read_attachment(store, RequestFactory().get("/"), inline=inline)

    assert await read("a1") == (
        "[rows.csv] is a text/csv file (9999 bytes), over the 1024-byte limit for "
        "returning a file's contents; it was described rather than read."
    )


@pytest.mark.django_db
async def test_a_text_file_under_the_cap_still_comes_back_whole() -> None:
    inline = AttachmentInlineConfig(max_bytes=1024)
    store = _FakeStore(_opened("text/csv", b"a,b\n1,2\n", name="rows.csv", size=8))
    read = _read_attachment(store, RequestFactory().get("/"), inline=inline)

    assert await read("a1") == "a,b\n1,2\n"


@pytest.mark.django_db
async def test_the_attached_result_says_a_later_run_may_not_have_the_content() -> None:
    """The persisted half must not out-claim what actually persists."""
    store = _FakeStore(_opened("application/pdf", b"%PDF-1.4", name="doc.pdf", size=8))
    read = _read_attachment(store, RequestFactory().get("/"))

    result = await read("a1")

    assert isinstance(result, ToolReturn)
    assert result.return_value == (
        "[doc.pdf] is a application/pdf file (8 bytes); its contents were attached when this "
        "tool ran. A later run, such as one that continues after an approval or an answer, may "
        "not have them. If you cannot see them now, call read_attachment again with the same id "
        "before using them."
    )


class _CountingHandle(io.BytesIO):
    def __init__(self, data: bytes) -> None:
        super().__init__(data)
        self.taken = 0

    def read(self, size: int | None = -1) -> bytes:
        chunk = super().read(size)
        self.taken += len(chunk)
        return chunk


def _counted(mime: str, handle: _CountingHandle, *, size: int) -> OpenedAttachment:
    ref = AttachmentRef(id="a1", name="big", mime=mime, size=size)
    return OpenedAttachment(ref=ref, content=handle)


@pytest.mark.parametrize("mime", ["text/plain", "application/pdf"])
async def test_an_undeclared_size_over_the_limit_is_read_no_further_than_the_limit(
    mime: str,
) -> None:
    handle = _CountingHandle(b"x" * 10_000)
    store = _FakeStore(_counted(mime, handle, size=0))
    read = _read_attachment(
        store, RequestFactory().get("/"), inline=AttachmentInlineConfig(max_bytes=100)
    )
    result = await read("a1")
    assert handle.taken == 101
    assert handle.closed
    assert "at least 101 bytes" in result


@pytest.mark.parametrize("mime", ["text/plain", "application/pdf"])
async def test_a_declared_size_over_the_limit_is_refused_unread(mime: str) -> None:
    handle = _CountingHandle(b"x" * 10_000)
    store = _FakeStore(_counted(mime, handle, size=10_000))
    read = _read_attachment(
        store, RequestFactory().get("/"), inline=AttachmentInlineConfig(max_bytes=100)
    )
    assert "(10000 bytes), over the 100-byte limit" in await read("a1")
    assert handle.taken == 0
    assert handle.closed


async def test_an_unreadable_type_is_closed_unread() -> None:
    handle = _CountingHandle(b"x" * 10_000)
    store = _FakeStore(_counted("application/zip", handle, size=10_000))
    read = _read_attachment(
        store, RequestFactory().get("/"), inline=AttachmentInlineConfig(max_bytes=100)
    )
    assert "application/zip file (10000 bytes)" in await read("a1")
    assert handle.taken == 0
    assert handle.closed


async def test_a_small_unreadable_type_under_the_limit_is_closed_unread() -> None:
    handle = _CountingHandle(b"x" * 50)
    store = _FakeStore(_counted("application/zip", handle, size=50))
    read = _read_attachment(
        store, RequestFactory().get("/"), inline=AttachmentInlineConfig(max_bytes=100)
    )
    assert await read("a1") == (
        "[big] is a application/zip file (50 bytes); its content is not text and was not inlined."
    )
    assert handle.taken == 0
    assert handle.closed


async def test_an_undeclared_size_is_read_and_returned_as_text() -> None:
    ref = AttachmentRef(id="a1", name="f", mime="text/plain", size=cast("Any", None))
    store = _FakeStore(OpenedAttachment(ref=ref, content=io.BytesIO(b"hello")))
    read = _read_attachment(store, RequestFactory().get("/"))
    assert await read("a1") == "hello"


async def test_a_stream_that_returns_short_reads_is_still_bounded() -> None:
    class _Trickle(_CountingHandle):
        def read(self, size: int | None = -1) -> bytes:
            return super().read(7 if size is None or size < 0 or size > 7 else size)

    handle = _Trickle(b"x" * 10_000)
    store = _FakeStore(_counted("text/plain", handle, size=0))
    read = _read_attachment(
        store, RequestFactory().get("/"), inline=AttachmentInlineConfig(max_bytes=100)
    )
    assert "at least 101 bytes" in await read("a1")
    assert handle.taken == 101


async def test_a_declared_size_under_the_limit_does_not_excuse_more_bytes() -> None:
    store = _FakeStore(_opened("text/plain", b"x" * 200, size=50))
    read = _read_attachment(
        store, RequestFactory().get("/"), inline=AttachmentInlineConfig(max_bytes=100)
    )
    assert "(at least 101 bytes)" in await read("a1")


async def test_non_utf8_text_over_the_limit_gets_the_text_note() -> None:
    store = _FakeStore(_opened("text/plain", b"\xff" * 200, name="bad.txt", size=0))
    read = _read_attachment(
        store, RequestFactory().get("/"), inline=AttachmentInlineConfig(max_bytes=100)
    )
    assert await read("a1") == (
        "[bad.txt] is a text/plain file (at least 101 bytes), over the 100-byte limit for "
        "returning a file's contents; it was described rather than read."
    )


async def test_the_handle_is_read_and_closed_off_the_event_loop() -> None:
    seen: list[str] = []

    def _where() -> str:
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return "off"
        return "on"

    class _Recording(io.BytesIO):
        def read(self, size: int | None = -1) -> bytes:
            seen.append(f"read {_where()}")
            return super().read(size)

        def close(self) -> None:
            seen.append(f"close {_where()}")
            super().close()

    ref = AttachmentRef(id="a1", name="f", mime="text/plain", size=2)
    store = _FakeStore(OpenedAttachment(ref=ref, content=_Recording(b"hi")))
    read = _read_attachment(store, RequestFactory().get("/"))
    assert await read("a1") == "hi"
    assert seen and set(seen) <= {"read off", "close off"}
    assert "close off" in seen


async def test_the_read_runs_on_the_thread_sensitive_thread() -> None:
    seen: list[int] = []

    class _Recording(io.BytesIO):
        def read(self, size: int | None = -1) -> bytes:
            seen.append(threading.get_ident())
            return super().read(size)

    ref = AttachmentRef(id="a1", name="f", mime="text/plain", size=2)
    store = _FakeStore(OpenedAttachment(ref=ref, content=_Recording(b"hi")))
    read = _read_attachment(store, RequestFactory().get("/"))
    assert await read("a1") == "hi"
    assert set(seen) == {await sync_to_async(threading.get_ident)()}


async def _until(condition: Any) -> None:
    for _ in range(200):
        if condition():
            return
        await asyncio.sleep(0.01)


async def test_a_read_cancelled_while_queued_still_closes_the_handle() -> None:
    gate = threading.Event()
    handle = _CountingHandle(b"hello")
    store = _FakeStore(_counted("text/plain", handle, size=5))
    read = _read_attachment(store, RequestFactory().get("/"))

    blocker = asyncio.ensure_future(sync_to_async(gate.wait)())
    await asyncio.sleep(0.05)
    task = asyncio.ensure_future(read("a1"))
    await _until(lambda: store.opened_ids)
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    gate.set()
    await blocker
    await _until(lambda: handle.closed)

    assert handle.closed


async def test_a_read_cancelled_while_the_store_is_opening_still_closes_the_handle() -> None:
    release = asyncio.Event()
    handle = _CountingHandle(b"hello")
    opened = _counted("text/plain", handle, size=5)

    class _Slow(_FakeStore):
        async def open(self, attachment_id: str, *, request: HttpRequest) -> OpenedAttachment:
            await release.wait()
            return opened

    store = _Slow(None)
    read = _read_attachment(store, RequestFactory().get("/"))

    task = asyncio.ensure_future(read("a1"))
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    release.set()
    await _until(lambda: handle.closed)

    assert handle.closed


async def test_a_store_failure_reaches_the_caller_through_the_shield() -> None:
    class _Broken(_FakeStore):
        async def open(self, attachment_id: str, *, request: HttpRequest) -> OpenedAttachment:
            raise RuntimeError("store down")

    read = _read_attachment(_Broken(None), RequestFactory().get("/"))
    with pytest.raises(RuntimeError, match="store down"):
        await read("a1")


async def test_a_failure_after_the_caller_cancelled_is_not_reported_unretrieved() -> None:
    release = asyncio.Event()

    class _Late(_FakeStore):
        async def open(self, attachment_id: str, *, request: HttpRequest) -> OpenedAttachment:
            await release.wait()
            raise RuntimeError("store down")

    loop = asyncio.get_running_loop()
    reported: list[dict[str, Any]] = []
    loop.set_exception_handler(lambda _loop, context: reported.append(context))
    try:
        task = asyncio.ensure_future(_read_attachment(_Late(None), RequestFactory().get("/"))("a1"))
        await asyncio.sleep(0.05)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        del task
        release.set()
        for _ in range(5):
            await asyncio.sleep(0)
        gc.collect()
    finally:
        loop.set_exception_handler(None)

    assert "Task exception was never retrieved" not in [c["message"] for c in reported]
