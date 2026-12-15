from __future__ import annotations

import asyncio
import copy
from typing import Any

import pytest
from pydantic_ai.messages import FilePart, ModelMessage, ModelRequest, ModelResponse, UserPromptPart
from pydantic_ai.models import ModelRequestParameters
from pydantic_ai.models.google import GoogleModel
from pydantic_ai.providers.google import GoogleProvider

from django_spec_agents.contrib.store.strip_inline_binary_parts import strip_inline_binary_parts
from tests.contrib.store.enqueued_activities import enqueued_activities, replayed
from tests.contrib.store.preserved_files import PNG, preserved_thread

STRIPPED = "django_spec_agents_stripped_file"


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


def _preserved() -> dict[str, Any]:
    return preserved_thread()[2]


def _loaded(messages: list[Any]) -> list[ModelMessage]:
    return replayed(messages, preserve_file_data=True)


def _without_files(history: list[ModelMessage]) -> list[tuple[str, list[str], Any]]:
    kept = [(m, [p for p in m.parts if not isinstance(p, FilePart)]) for m in history]
    return [
        (type(m).__name__, [repr(p.content) for p in parts], m.metadata)
        for m, parts in kept
        if parts
    ]


def _file_count(history: list[ModelMessage]) -> int:
    return sum(isinstance(part, FilePart) for message in history for part in message.parts)


def _sent_to_gemini(history: list[ModelMessage]) -> list[Any]:
    model = GoogleModel("gemini-2.5-flash", provider=GoogleProvider(api_key="unused"))
    closing = ModelRequest(parts=[UserPromptPart("go on")])
    _, contents = asyncio.run(model._map_messages([*history, closing], ModelRequestParameters()))
    return [part for content in contents for part in content["parts"]]


def test_a_preserved_file_stays_unless_asked_and_the_default_result_is_unchanged() -> None:
    thread = preserved_thread()

    assert strip_inline_binary_parts(thread) == (thread, False)


def test_include_preserved_keeps_the_place_and_the_fields_and_drops_the_url_and_the_type() -> None:
    thread = preserved_thread()
    content = {k: v for k, v in thread[2]["content"].items() if k != "url"}

    stripped, changed = strip_inline_binary_parts(thread, include_preserved=True)

    assert changed is True
    assert stripped[2] == {
        **thread[2],
        "activityType": "django_spec_agents_stripped_file",
        "content": content,
    }
    assert content == {"media_type": "image/png"}
    assert [m for i, m in enumerate(stripped) if i != 2] == [
        m for i, m in enumerate(thread) if i != 2
    ]
    assert strip_inline_binary_parts(stripped, include_preserved=True) == (stripped, False)


def test_a_stripped_file_is_not_loaded_and_never_reaches_a_model() -> None:
    thread = preserved_thread()
    stripped, _ = strip_inline_binary_parts(thread, include_preserved=True)

    before, after = _loaded(thread), _loaded(stripped)

    assert _file_count(before) == 1
    assert _file_count(after) == 0
    assert _without_files(after) == _without_files(before)
    assert any("inline_data" in part for part in _sent_to_gemini(before))
    assert not any("inline_data" in part for part in _sent_to_gemini(after))


def test_a_stripped_file_among_an_enqueued_activitys_messages_is_not_loaded_either() -> None:
    [activity] = enqueued_activities(
        (ModelResponse(parts=[FilePart(PNG)]), "then"), preserve_file_data=True
    )
    stripped, changed = strip_inline_binary_parts([activity], include_preserved=True)

    before, after = _loaded([activity]), _loaded(stripped)

    assert changed is True
    assert stripped[0]["content"]["messages"][0]["activityType"] == STRIPPED
    assert "url" not in stripped[0]["content"]["messages"][0]["content"]
    assert stripped[0]["content"]["messages"][1] == activity["content"]["messages"][1]
    assert _file_count(before) == 1
    assert _file_count(after) == 0
    assert _without_files(after) == _without_files(before)
    assert not any("inline_data" in part for part in _sent_to_gemini(after))
    assert strip_inline_binary_parts([activity]) == ([activity], False)


@pytest.mark.parametrize(
    "url",
    [
        pytest.param("https://example.test/a.png", id="http-url"),
        pytest.param("https://example.test/a;base64,QUJD", id="http-url-with-the-marker"),
        pytest.param("data:image/png,QUJD", id="data-url-not-base64"),
        pytest.param("data:image/png;base64,", id="data-url-with-no-payload"),
        pytest.param("", id="empty"),
        pytest.param(None, id="not-a-string"),
    ],
)
def test_a_preserved_file_with_no_base64_payload_holds_no_bytes(url: Any) -> None:
    activity = _preserved()
    activity["content"]["url"] = url

    assert strip_inline_binary_parts([activity], include_preserved=True) == ([activity], False)


@pytest.mark.parametrize(
    "activity",
    [
        pytest.param({"id": "a", "role": "activity", "content": {"url": "data:x;base64,QUJD"}}),
        pytest.param({"id": "a", "activityType": "pydantic_ai_file", "content": "data:x"}),
        pytest.param({"id": "a", "activityType": "pydantic_ai_file", "content": {}}),
        pytest.param(
            {
                "id": "a",
                "activityType": "pydantic_ai_compaction",
                "content": {"url": "data:x;base64,QUJD"},
            }
        ),
        pytest.param("a bare string"),
    ],
    ids=["no-type", "content-not-a-record", "no-url", "another-activity-type", "not-a-record"],
)
def test_only_a_file_activity_with_a_url_is_stripped(activity: Any) -> None:
    assert strip_inline_binary_parts([activity], include_preserved=True) == ([activity], False)


def test_a_message_list_that_is_not_a_list_is_handed_back() -> None:
    assert strip_inline_binary_parts("x", include_preserved=True) == ("x", False)
