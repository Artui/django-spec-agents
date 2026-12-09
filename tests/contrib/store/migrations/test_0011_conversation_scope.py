from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor

LABEL = "django_spec_agents_store"
BEFORE = "0010_spend_store"
AFTER = "0011_conversation_scope"

pytestmark = pytest.mark.django_db(transaction=True)


def _migrate(target: str) -> None:
    MigrationExecutor(connection).migrate([(LABEL, target)])


def _model(at: str) -> Any:
    state = MigrationExecutor(connection).loader.project_state((LABEL, at))
    return state.apps.get_model(LABEL, "StoredConversation")


@pytest.fixture
def migrated_forward() -> Iterator[None]:
    try:
        yield
    finally:
        _migrate(MigrationExecutor(connection).loader.graph.leaf_nodes(LABEL)[0][1])


@pytest.mark.usefixtures("migrated_forward")
def test_existing_rows_come_across_unscoped_and_still_unique() -> None:
    _migrate(BEFORE)
    _model(BEFORE).objects.create(owner_id="7", thread_id="t1", title="kept")

    _migrate(AFTER)
    rows = _model(AFTER).objects

    assert list(rows.values_list("thread_id", "scope", "title")) == [("t1", None, "kept")]
    rows.create(owner_id="7", scope="alpha", thread_id="t1")
    with pytest.raises(IntegrityError), transaction.atomic():
        rows.create(owner_id="7", thread_id="t1")
    with pytest.raises(IntegrityError), transaction.atomic():
        rows.create(owner_id="7", scope="alpha", thread_id="t1")
