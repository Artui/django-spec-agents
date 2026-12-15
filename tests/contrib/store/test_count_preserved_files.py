from __future__ import annotations

from typing import Any

import pytest
from pydantic_ai.messages import FilePart, ModelResponse

from django_spec_agents.contrib.store.count_preserved_files import count_preserved_files
from django_spec_agents.contrib.store.strip_inline_binary_parts import strip_inline_binary_parts
from tests.contrib.store.enqueued_activities import enqueued_activities
from tests.contrib.store.preserved_files import PNG, preserved_thread


def test_counts_a_preserved_file_and_none_once_it_is_stripped() -> None:
    thread = preserved_thread()
    stripped, _ = strip_inline_binary_parts(thread, include_preserved=True)

    assert count_preserved_files(thread) == 1
    assert count_preserved_files(stripped) == 0


def test_counts_a_preserved_file_among_an_enqueued_activitys_messages() -> None:
    [activity] = enqueued_activities(
        (ModelResponse(parts=[FilePart(PNG)]), "then"), preserve_file_data=True
    )
    stripped, _ = strip_inline_binary_parts([activity], include_preserved=True)

    assert count_preserved_files([activity]) == 1
    assert count_preserved_files(stripped) == 0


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
def test_a_preserved_file_with_no_base64_payload_is_not_counted(url: Any) -> None:
    activity = preserved_thread()[2]
    activity["content"]["url"] = url

    assert count_preserved_files([activity]) == 0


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
def test_only_a_file_activity_with_a_url_is_counted(activity: Any) -> None:
    assert count_preserved_files([activity]) == 0


def test_a_message_list_that_is_not_a_list_counts_none() -> None:
    assert count_preserved_files("x") == 0
