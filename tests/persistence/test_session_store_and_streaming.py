from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from django.contrib.sessions.middleware import SessionMiddleware
from django.http import HttpRequest, HttpResponse, StreamingHttpResponse
from django.test import RequestFactory

from django_spec_agents.persistence.django_session_conversation_store import (
    DjangoSessionConversationStore,
)
from django_spec_agents.persistence.types.conversation import Conversation

_STORE = DjangoSessionConversationStore()


async def _save(request: HttpRequest) -> None:
    await _STORE.save(Conversation(thread_id="t1", messages=[]), request=request)


async def _before_the_response(request: HttpRequest) -> HttpResponse:
    await _save(request)
    return HttpResponse("done")


async def _while_it_streams(request: HttpRequest) -> StreamingHttpResponse:
    async def body() -> AsyncIterator[bytes]:
        yield b"working"
        await _save(request)
        yield b"done"

    return StreamingHttpResponse(body())


@pytest.mark.parametrize(
    ("view", "kept"), [(_before_the_response, True), (_while_it_streams, False)]
)
async def test_a_thread_is_kept_only_when_saved_before_the_response_starts(
    view: Any, kept: bool, settings: Any, tmp_path: Path
) -> None:
    settings.SESSION_ENGINE = "django.contrib.sessions.backends.file"
    settings.SESSION_FILE_PATH = str(tmp_path)
    first = RequestFactory().get("/")
    first.COOKIES[settings.SESSION_COOKIE_NAME] = await _signed_in_session(settings)
    response: Any = await SessionMiddleware(view)(first)
    if response.streaming:
        assert [part async for part in response] == [b"working", b"done"]
    assert await _STORE.exists("t1", request=first)

    later = RequestFactory().get("/")
    later.COOKIES.update(first.COOKIES)
    found: list[bool] = []

    async def look(request: HttpRequest) -> HttpResponse:
        found.append(await _STORE.exists("t1", request=request))
        return HttpResponse()

    await SessionMiddleware(look)(later)
    assert found == [kept]


async def _signed_in_session(settings: Any) -> str:
    """A session that exists already, so that only the write under test is in question."""
    made: list[Any] = []

    async def sign_in(request: HttpRequest) -> HttpResponse:
        request.session["user"] = "7"
        made.append(request.session)
        return HttpResponse()

    await SessionMiddleware(sign_in)(RequestFactory().get("/"))
    return made[0].session_key
