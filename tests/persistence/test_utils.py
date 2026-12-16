from __future__ import annotations

from types import SimpleNamespace

import pytest
from django.contrib.sessions.backends.cache import SessionStore
from django.http import HttpRequest
from django.test import RequestFactory, override_settings

from django_spec_agents.persistence.anonymous_operation_error import AnonymousOperationError
from django_spec_agents.persistence.utils import (
    derive_preview,
    derive_title,
    owner_id_for,
    resolve_owner_id,
)


def _request_for(*, is_authenticated: bool, pk: int | None) -> HttpRequest:
    request = RequestFactory().get("/")
    request.user = SimpleNamespace(is_authenticated=is_authenticated, pk=pk)  # type: ignore[attr-defined]
    return request


def _anon_request() -> HttpRequest:
    return _request_for(is_authenticated=False, pk=None)


def test_owner_id_none_when_no_user() -> None:
    assert owner_id_for(RequestFactory().get("/")) is None


def test_owner_id_for_authenticated_user() -> None:
    assert owner_id_for(_request_for(is_authenticated=True, pk=42)) == "42"


def test_owner_id_none_for_anonymous_user() -> None:
    assert owner_id_for(_anon_request()) is None


def test_resolve_owner_id_returns_pk_for_authenticated_user() -> None:
    request = _request_for(is_authenticated=True, pk=42)
    assert resolve_owner_id(request, allow_anonymous=False) == "42"


def test_resolve_owner_id_refuses_anonymous_when_disallowed() -> None:
    """Refuse by default, rather than sharing one bucket among all anonymous visitors."""
    with pytest.raises(AnonymousOperationError):
        resolve_owner_id(_anon_request(), allow_anonymous=False)


@override_settings(SESSION_ENGINE="django.contrib.sessions.backends.cache")
def test_resolve_owner_id_buckets_anonymous_by_existing_session() -> None:
    request = _anon_request()
    session = SessionStore()
    session.create()  # a browser that already has a session
    request.session = session  # type: ignore[attr-defined]
    assert resolve_owner_id(request, allow_anonymous=True) == f"anon:{session.session_key}"


@override_settings(SESSION_ENGINE="django.contrib.sessions.backends.cache")
def test_resolve_owner_id_creates_a_session_when_the_browser_has_none() -> None:
    request = _anon_request()
    request.session = SessionStore()  # no session_key yet  # type: ignore[attr-defined]
    owner = resolve_owner_id(request, allow_anonymous=True)
    assert owner.startswith("anon:")
    assert request.session.session_key is not None


def test_derive_title_from_first_user_message() -> None:
    messages = [
        {"id": "a0", "role": "assistant", "content": "welcome"},
        {"id": "u1", "role": "user", "content": "  book a   flight  "},
        {"id": "u2", "role": "user", "content": "to paris"},
    ]
    # First *user* message wins, whitespace collapsed.
    assert derive_title(messages) == "book a flight"


def test_derive_title_falls_back_without_user_text() -> None:
    assert derive_title([{"id": "a0", "role": "assistant", "content": "hi"}]) == (
        "New conversation"
    )
    # A user message with only whitespace is skipped, not titled.
    assert derive_title([{"id": "u1", "role": "user", "content": "   "}]) == "New conversation"


def test_derive_title_truncates_long_text() -> None:
    title = derive_title([{"id": "u1", "role": "user", "content": "x" * 100}])
    assert len(title) == 60
    assert title.endswith("…")


@pytest.mark.parametrize(
    ("text", "title"),
    [
        ("/weekly-recap", "Weekly recap"),
        ("  /weekly-recap\n", "Weekly recap"),
        ("/list_projects", "List projects"),
        ("/invoices.retrieve", "Invoices retrieve"),
        ("/a__weird--name", "A weird name"),
        ("/recap-", "Recap"),
        ("/2fa-setup", "2fa setup"),
        ("/totalPages", "Total pages"),
        ("/TotalPages", "Total pages"),
        ("/line2Total", "Line2 total"),
        ("/listInvoices.retrieve", "List invoices retrieve"),
        ("/optionA", "Option A"),
        ("/invoiceID", "Invoice ID"),
        ("/userIDs", "User IDs"),
        ("/parseURLPath", "Parse URL path"),
        ("/HTTPServer", "HTTP server"),
        ("/OAuth", "OAuth"),
        ("/URL", "URL"),
        ("/search", "Search"),
    ],
)
def test_derive_title_puts_a_lone_command_in_words(text: str, title: str) -> None:
    """The labels agents-web-components' ``prettifyToolName`` gives the same names."""
    assert derive_title([{"id": "u1", "role": "user", "content": text}]) == title


@pytest.mark.parametrize(
    "text", ["/weekly-recap for March", "see /weekly-recap", "/", "/_x", "/a/b", "/café", "//a"]
)
def test_derive_title_keeps_any_other_text_as_written(text: str) -> None:
    assert derive_title([{"id": "u1", "role": "user", "content": text}]) == text


def test_derive_title_measures_a_command_in_words() -> None:
    """Spacing out the capitals takes the title past the limit the token was under."""
    title = derive_title([{"id": "u1", "role": "user", "content": "/x" + "aB" * 28}])
    assert len(title) == 60
    assert title.endswith("…")


@pytest.mark.parametrize("role", ["tool", "system", "developer", "reasoning", "activity", None])
def test_derive_preview_reads_only_what_the_user_and_the_assistant_said(role: str | None) -> None:
    other = {"id": "x1", "role": role, "content": '{"items":[{}]}'}
    said = {"id": "u1", "role": "user", "content": "list my orders"}
    assert derive_preview([said, other]) == "list my orders"
    assert derive_preview([other]) == ""


def test_derive_preview_uses_latest_text() -> None:
    messages = [
        {"id": "u1", "role": "user", "content": "first"},
        {"id": "a1", "role": "assistant", "content": "last reply"},
    ]
    assert derive_preview(messages) == "last reply"


def test_derive_preview_empty_when_no_text() -> None:
    assert derive_preview([]) == ""
    # A message whose content is None contributes no preview text.
    assert derive_preview([{"id": "a1", "role": "assistant", "content": None}]) == ""


def test_derive_helpers_accept_object_style_records() -> None:
    """The stored shape is JSON, but a transport may hand objects straight through."""
    messages = [
        SimpleNamespace(role="assistant", content="welcome"),
        SimpleNamespace(role="user", content="book a flight"),
    ]
    assert derive_title(messages) == "book a flight"
    assert derive_preview(messages) == "book a flight"
