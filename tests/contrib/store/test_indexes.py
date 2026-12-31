from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest
from django.db import connection
from django.db.models import Model
from django.test.utils import CaptureQueriesContext

from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.contrib.store.default_step_store import DefaultStepStore
from django_spec_agents.contrib.store.models import (
    ConversationAttachment,
    StoredAttachment,
    StoredConversation,
    StoredMessage,
    StoredRun,
    StoredRunEvent,
    StoredSnapshot,
    StoredSnapshotKey,
    StoredStepEvent,
    StoredToolEffect,
)
from django_spec_agents.contrib.store.utils import run_ids_in, step_rows
from tests.request_helpers import authed_request

pytestmark = pytest.mark.django_db

INDEXED_COLUMNS: dict[type[Model], set[tuple[str, ...]]] = {
    StoredRun: {
        ("owner_id", "run_id"),
        ("owner_id", "started_at"),
        ("owner_id", "conversation_id", "started_at"),
    },
    StoredConversation: {
        ("owner_id", "scope", "thread_id"),
        ("owner_id", "thread_id"),
        ("owner_id", "scope", "updated_at"),
    },
    StoredMessage: {("conversation_id", "position")},
    StoredRunEvent: {("log_id", "seq")},
    ConversationAttachment: {("conversation_id", "attachment_id"), ("attachment_id",)},
    StoredStepEvent: {
        ("owner_id", "run_id", "idempotency_digest"),
        ("owner_id", "conversation_id", "run_id"),
    },
    StoredSnapshot: {("owner_id", "run_id"), ("owner_id", "conversation_id", "run_id")},
    StoredSnapshotKey: {("owner_id", "run_id", "idempotency_digest")},
    StoredToolEffect: {("owner_id", "run_id", "tool_call_id")},
    StoredAttachment: {("owner_id", "attachment_id"), ("owner_id", "sha256"), ("file",)},
}


@pytest.mark.parametrize("model", INDEXED_COLUMNS, ids=lambda model: model.__name__)
def test_a_table_is_indexed_for_its_queries_and_no_more(model: type[Model]) -> None:
    with connection.cursor() as cursor:
        found = connection.introspection.get_constraints(cursor, model._meta.db_table)

    indexed = {
        tuple(info["columns"])
        for info in found.values()
        if (info["index"] or info["unique"]) and not info["primary_key"]
    }

    assert indexed == INDEXED_COLUMNS[model]


def _plan(run: Callable[[], Any]) -> str:
    """SQLite's plan for the one query ``run`` makes."""
    with CaptureQueriesContext(connection) as queries:
        run()
    (query,) = queries.captured_queries
    with connection.cursor() as cursor:
        cursor.execute(f"EXPLAIN QUERY PLAN {query['sql']}")
        return " / ".join(row[-1] for row in cursor.fetchall())


@pytest.mark.skipif(connection.vendor != "sqlite", reason="reads SQLite's query plan")
def test_the_runs_of_a_thread_are_found_by_the_thread() -> None:
    store = DefaultStepStore(authed_request("7"))

    plan = _plan(lambda: store._list_runs(None, "t1"))

    assert "(owner_id=? AND conversation_id=?)" in plan, plan
    assert "TEMP B-TREE" not in plan, plan


@pytest.mark.skipif(connection.vendor != "sqlite", reason="reads SQLite's query plan")
@pytest.mark.parametrize("model", [StoredSnapshot, StoredStepEvent, StoredRun])
def test_pruning_a_thread_reads_no_other_thread_of_its_owner(model: type[Model]) -> None:
    (rows,) = (rows for rows in step_rows("7", "t1") if rows.model is model)

    plan = _plan(lambda: run_ids_in([rows]))

    assert "(owner_id=? AND conversation_id=?)" in plan, plan


@pytest.mark.skipif(connection.vendor != "sqlite", reason="reads SQLite's query plan")
@pytest.mark.parametrize("scope", [None, "agent-1"])
def test_the_conversation_list_is_read_in_order_from_its_scope(scope: str | None) -> None:
    store = DefaultConversationStore(scope=scope)

    plan = _plan(lambda: store._list("7", 20))

    assert "(owner_id=? AND scope=?)" in plan, plan
    assert "TEMP B-TREE" not in plan, plan


@pytest.mark.skipif(connection.vendor != "postgresql", reason="reads PostgreSQL's query plan")
@pytest.mark.parametrize("scope", [None, "agent-1"])
def test_postgresql_reads_the_conversation_list_in_order_too(scope: str | None) -> None:
    """``scope IS NULL`` does not fix the column there, so the order has to name it."""
    store = DefaultConversationStore(scope=scope)
    with CaptureQueriesContext(connection) as queries:
        store._list("7", 20)
    (query,) = queries.captured_queries

    with connection.cursor() as cursor:
        for unwanted in ("sort", "seqscan", "bitmapscan"):
            cursor.execute(f"SET LOCAL enable_{unwanted} = off")
        cursor.execute(f"EXPLAIN {query['sql']}")
        plan = " / ".join(row[0] for row in cursor.fetchall())

    assert "Index" in plan, plan
    assert "Sort" not in plan, plan
