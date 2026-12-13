from __future__ import annotations

from datetime import UTC, datetime
from io import StringIO
from typing import Any

import pytest
from django.core.management import call_command
from django.db import connection
from django.db.models.signals import post_delete
from django.test import override_settings
from django.test.utils import CaptureQueriesContext

from django_spec_agents.contrib.store.models import StoredSnapshot
from tests.contrib.store.reads_elsewhere import ReadsElsewhere

pytestmark = pytest.mark.django_db

COMMAND = "agent_store_prune_snapshots"


def _row(run_id: str, step: int, state: str = "complete", owner: str = "7") -> None:
    StoredSnapshot.objects.create(
        owner_id=owner,
        run_id=run_id,
        step_index=step,
        timestamp=datetime(2026, 1, 1, tzinfo=UTC),
        state=state,
    )


def _run(*args: str) -> str:
    out = StringIO()
    call_command(COMMAND, *args, stdout=out)
    return out.getvalue()


def _kept() -> set[tuple[str, str, int]]:
    return set(StoredSnapshot.objects.values_list("owner_id", "run_id", "step_index"))


def _seed() -> None:
    for step in range(3):
        _row("done", step)
    _row("mixed", 0)
    _row("mixed", 1, "interrupted")
    _row("mixed", 2, "interrupted")
    _row("stopped", 0, "interrupted")
    _row("stopped", 1, "interrupted")
    _row("closed", 0, "interrupted")
    _row("closed", 1)
    _row("done", 0, owner="8")
    _row("done", 1, owner="8")


def test_prunes_stored_rows_by_the_rule_a_save_applies() -> None:
    _seed()

    assert _run() == "Deleted 6 snapshot row(s).\n"

    assert _kept() == {
        ("7", "done", 2),
        ("7", "mixed", 0),
        ("7", "mixed", 2),
        ("7", "stopped", 1),
        ("7", "closed", 1),
        ("8", "done", 1),
    }


def test_dry_run_reports_and_changes_nothing() -> None:
    _seed()
    before = _kept()

    assert _run("--dry-run") == "Would delete 6 snapshot row(s).\n"

    assert _kept() == before


def test_no_body_is_read_where_a_delete_signal_is_connected() -> None:
    _seed()

    def listener(**kwargs: Any) -> None: ...

    post_delete.connect(listener)
    try:
        with CaptureQueriesContext(connection) as ran:
            assert _run() == "Deleted 6 snapshot row(s).\n"
    finally:
        post_delete.disconnect(listener)

    assert not any('"messages"' in query["sql"] for query in ran.captured_queries)


def test_reads_the_database_it_deletes_from() -> None:
    _seed()

    with override_settings(DATABASE_ROUTERS=[ReadsElsewhere()]):
        assert _run("--dry-run") == "Would delete 6 snapshot row(s).\n"
        assert _run() == "Deleted 6 snapshot row(s).\n"


def test_a_second_run_finds_nothing() -> None:
    _seed()
    _run()

    assert _run() == "Deleted 0 snapshot row(s).\n"


def test_deletes_in_batches(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "django_spec_agents.contrib.store.management.commands.agent_store_prune_snapshots._BATCH", 2
    )
    for step in range(6):
        _row("r", step)

    assert _run() == "Deleted 5 snapshot row(s).\n"

    assert _kept() == {("7", "r", 5)}
