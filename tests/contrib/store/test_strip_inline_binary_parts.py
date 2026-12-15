from __future__ import annotations

import copy
from typing import Any

import pytest

from django_spec_agents.contrib.store.strip_inline_binary_parts import strip_inline_binary_parts


def _document_part(value: str = "UERGQllURVM=") -> dict[str, Any]:
    return {
        "type": "document",
        "source": {"type": "data", "value": value, "mime_type": "application/pdf"},
        "metadata": None,
    }


def test_removes_an_inlined_document() -> None:
    messages = [{"id": "u1", "role": "user", "content": [_document_part()]}]

    stripped, changed = strip_inline_binary_parts(messages)

    assert changed is True
    assert stripped == [{"id": "u1", "role": "user", "content": []}]


def test_preserves_ids_and_non_standard_fields() -> None:
    messages = [
        {
            "id": "u1",
            "role": "user",
            "content": [{"type": "text", "text": "look at this"}, _document_part()],
            "attachments": [{"id": "a1", "name": "budget.pdf"}],
            "name": None,
        }
    ]

    stripped, changed = strip_inline_binary_parts(messages)

    assert changed is True
    assert stripped == [
        {
            "id": "u1",
            "role": "user",
            "content": [{"type": "text", "text": "look at this"}],
            "attachments": [{"id": "a1", "name": "budget.pdf"}],
            "name": None,
        }
    ]


@pytest.mark.parametrize(
    "part",
    [
        pytest.param({"type": "text", "text": "hello"}, id="text-part"),
        pytest.param(
            {"type": "document", "source": {"type": "url", "value": "https://example.test/a.pdf"}},
            id="document-fetched-by-url",
        ),
        pytest.param({"type": "document"}, id="document-with-no-source"),
        pytest.param({"type": "document", "source": "data"}, id="source-is-not-a-record"),
        pytest.param("a bare string part", id="part-is-not-a-record"),
    ],
)
def test_keeps_a_part_that_carries_no_bytes(part: Any) -> None:
    messages = [{"id": "u1", "role": "user", "content": [part]}]

    stripped, changed = strip_inline_binary_parts(messages)

    assert changed is False
    assert stripped == messages


@pytest.mark.parametrize("kind", ["audio", "document", "image", "video"])
def test_removes_every_kind_of_inlined_file(kind: str) -> None:
    messages = [{"id": "u1", "content": [{**_document_part(), "type": kind}]}]

    _, changed = strip_inline_binary_parts(messages)

    assert changed is True


@pytest.mark.parametrize(
    "messages",
    [
        pytest.param(
            [{"id": "u1", "role": "user", "content": "book a flight"}], id="string-content"
        ),
        pytest.param(["not a message"], id="message-is-not-a-record"),
        pytest.param({"messages": []}, id="messages-is-not-a-list"),
    ],
)
def test_leaves_a_payload_without_parts_alone(messages: Any) -> None:
    stripped, changed = strip_inline_binary_parts(messages)

    assert changed is False
    assert stripped == messages


def _activity(content: Any, activity_type: str = "pydantic_ai_enqueued_messages") -> dict[str, Any]:
    return {"id": "a1", "role": "activity", "activityType": activity_type, "content": content}


def _delivery(*parts: Any, **fields: Any) -> dict[str, Any]:
    return {"id": "d1", "role": "user", "content": list(parts), **fields}


def test_removes_the_inlined_files_of_an_enqueued_delivery_and_nothing_else() -> None:
    text = {"type": "text", "text": "see attached"}
    link = {"type": "image", "source": {"type": "url", "value": "https://example.test/a.png"}}
    messages = [
        _activity(
            {
                "messages": [
                    _delivery(text, _document_part(), link, attachments=[{"id": "a1"}]),
                    _delivery(text, id="d2"),
                ],
                "note": "kept",
            }
        )
    ]
    before = copy.deepcopy(messages)

    stripped, changed = strip_inline_binary_parts(messages)

    assert changed is True
    assert stripped == [
        _activity(
            {
                "messages": [
                    _delivery(text, link, attachments=[{"id": "a1"}]),
                    _delivery(text, id="d2"),
                ],
                "note": "kept",
            }
        )
    ]
    assert messages == before


@pytest.mark.parametrize("kind", ["audio", "document", "image", "video"])
def test_removes_every_kind_of_inlined_file_from_an_enqueued_delivery(kind: str) -> None:
    messages = [_activity({"messages": [_delivery({**_document_part(), "type": kind})]})]

    stripped, changed = strip_inline_binary_parts(messages)

    assert changed is True
    assert stripped == [_activity({"messages": [_delivery()]})]


def test_keeps_a_delivery_that_was_only_a_file_with_empty_content() -> None:
    messages = [_activity({"messages": [_delivery(_document_part())]})]

    stripped, changed = strip_inline_binary_parts(messages)

    assert changed is True
    assert stripped == [_activity({"messages": [_delivery()]})]


def test_leaves_another_activity_type_alone() -> None:
    messages = [_activity({"messages": [_delivery(_document_part())]}, "a_custom_activity")]

    stripped, changed = strip_inline_binary_parts(messages)

    assert changed is False
    assert stripped == messages


@pytest.mark.parametrize(
    "content",
    [
        pytest.param("not a record", id="content-is-not-a-record"),
        pytest.param(None, id="content-is-missing"),
        pytest.param({}, id="no-messages"),
        pytest.param({"messages": "not a list"}, id="messages-is-not-a-list"),
        pytest.param({"messages": 7}, id="messages-is-not-iterable"),
        pytest.param({"messages": {"d1": _delivery()}}, id="messages-is-a-record"),
        pytest.param({"messages": ["not a record", 7, None]}, id="deliveries-are-not-records"),
        pytest.param(
            {"messages": [{"id": "d1", "content": "see attached"}, {"id": "d2"}]},
            id="deliveries-with-no-parts",
        ),
        pytest.param(
            {"messages": [_delivery({"type": "text", "text": "hi"})]}, id="deliveries-with-no-files"
        ),
    ],
)
def test_leaves_an_enqueued_activity_without_inline_files_alone(content: Any) -> None:
    messages = [_activity(content)]
    before = copy.deepcopy(messages)

    stripped, changed = strip_inline_binary_parts(messages)

    assert changed is False
    assert stripped == before


def test_strips_the_deliveries_that_hold_files_beside_ones_that_are_not_records() -> None:
    messages = [_activity({"messages": ["junk", _delivery(_document_part()), {"content": "x"}]})]

    stripped, changed = strip_inline_binary_parts(messages)

    assert changed is True
    assert stripped == [_activity({"messages": ["junk", _delivery(), {"content": "x"}]})]
