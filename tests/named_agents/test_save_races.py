from __future__ import annotations

import sqlite3
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from typing import Any

import pytest
from django.db import OperationalError, connection, transaction
from django.db.models.signals import post_save, pre_save
from django.test.utils import CaptureQueriesContext

from django_spec_agents.named_agents.utils import pause_agents, written_agents
from tests.named_agents.testapp.models import TeamAgent

pytestmark = pytest.mark.django_db(transaction=True)

on_postgresql = pytest.mark.skipif(connection.vendor != "postgresql", reason="needs row locks")
on_sqlite = pytest.mark.skipif(connection.vendor != "sqlite", reason="asks SQLite's own lock")

GUARD = 30.0


def _pause() -> None:
    pause_agents(written_agents(TeamAgent), "why")


def _row() -> tuple[bool, str, str]:
    return TeamAgent.objects.values_list("enabled", "paused_reason", "agent_id").get()


def _backend() -> int:
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_backend_pid()")
        return cursor.fetchone()[0]


def _until_blocked(pid: int, done: threading.Event) -> None:
    """Return once the connection `pid` waits for another's lock, or `done` is set."""
    deadline = time.monotonic() + GUARD
    while not done.wait(timeout=0.02):
        assert time.monotonic() < deadline, "neither blocked nor done"
        with connection.cursor() as cursor:
            cursor.execute("SELECT cardinality(pg_blocking_pids(%s))", [pid])
            if cursor.fetchone()[0]:
                return


@contextmanager
def _beside(work: Callable[[], None]) -> Iterator[threading.Event]:
    """Run `work` on a connection of its own; the event is set when it has ended."""
    done, errors = threading.Event(), []

    def run() -> None:
        try:
            work()
        except BaseException as error:
            errors.append(error)
        finally:
            done.set()
            connection.close()

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    yield done
    thread.join(timeout=GUARD)
    assert (errors, thread.is_alive()) == ([], False)


@contextmanager
def _before_the_write(work: Callable[[], None]) -> Iterator[None]:
    """Run `work` in a save that has read the row and not written it."""

    def receive(**_: Any) -> None:
        work()

    pre_save.connect(receive, sender=TeamAgent)
    try:
        yield
    finally:
        pre_save.disconnect(receive, sender=TeamAgent)


@on_postgresql
@pytest.mark.parametrize("fields", [None, ["enabled", "agent_id"]])
def test_a_pause_that_lands_during_a_save_stays(triage: TeamAgent, fields: Any) -> None:
    held, pids, go, known = TeamAgent.objects.get(), [], threading.Event(), threading.Event()

    def pause() -> None:
        pids.append(_backend())
        known.set()
        assert go.wait(timeout=GUARD)
        _pause()

    held.agent_id = "other"
    with _beside(pause) as paused:
        assert known.wait(timeout=GUARD)

        def let_it_pause() -> None:
            go.set()
            _until_blocked(pids[0], paused)

        with _before_the_write(let_it_pause):
            held.save(update_fields=fields)

    assert _row() == (False, "why", "other")


@on_postgresql
def test_a_save_that_begins_during_a_pause_waits_for_it(triage: TeamAgent) -> None:
    held, saver = TeamAgent.objects.get(), _backend()
    begun, saved = threading.Event(), threading.Event()

    def pause() -> None:
        with transaction.atomic():
            _pause()
            begun.set()
            _until_blocked(saver, saved)

    held.agent_id = "other"
    with _beside(pause):
        assert begun.wait(timeout=GUARD)
        held.save()
        saved.set()

    assert _row() == (False, "why", "other")
    assert (held.enabled, held.paused_reason) == (False, "why")


@on_postgresql
def test_saves_by_two_transactions_that_each_point_a_row_here_both_end(triage: TeamAgent) -> None:
    table, both = TeamAgent._meta.db_table, threading.Barrier(2)
    with connection.cursor() as cursor:
        cursor.execute(f"CREATE TABLE referrer (agent_id bigint REFERENCES {table} (id))")

    def point_and_save() -> None:
        with transaction.atomic():
            held = TeamAgent.objects.get()
            with connection.cursor() as cursor:
                cursor.execute("INSERT INTO referrer VALUES (%s)", [held.pk])
            both.wait(timeout=GUARD)
            held.save()

    try:
        with _beside(point_and_save):
            point_and_save()
    finally:
        with connection.cursor() as cursor:
            cursor.execute("DROP TABLE referrer")


@on_sqlite
def test_a_save_on_sqlite_lets_no_other_write_begin_before_its_own(triage: TeamAgent) -> None:
    held, refused = TeamAgent.objects.get(), []

    def begin_a_write() -> None:
        name = connection.settings_dict["NAME"]
        with closing(sqlite3.connect(name, timeout=0, isolation_level=None)) as other:
            try:
                other.execute("BEGIN IMMEDIATE")
            except sqlite3.OperationalError as error:
                refused.append(str(error))

    with _before_the_write(begin_a_write):
        held.save()

    assert refused == ["database is locked"]


@on_sqlite
def test_where_the_database_locks_rows_the_first_statement_asks_for_the_lock(
    triage: TeamAgent, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(connection.features, "has_select_for_update", True)

    refused = pytest.raises(OperationalError, match='near "FOR"')
    with CaptureQueriesContext(connection) as ran, refused:
        triage.save()

    assert [query["sql"].split()[0] for query in ran.captured_queries][:2] == ["BEGIN", "SELECT"]


def test_an_enable_whose_transaction_was_rolled_back_can_be_done_again(triage: TeamAgent) -> None:
    _pause()
    agent = TeamAgent.objects.get()
    agent.enabled = True
    with pytest.raises(ZeroDivisionError), transaction.atomic():
        agent.save()
        1 / 0  # noqa: B018
    assert _row()[:2] == (False, "why")

    agent.save()
    assert _row()[:2] == (True, "")

    _pause()
    agent.save()
    assert _row()[:2] == (False, "why")


def test_a_post_save_receiver_runs_before_the_commit(triage: TeamAgent) -> None:
    inside: list[bool] = []

    def receive(**_: Any) -> None:
        inside.append(connection.in_atomic_block)

    post_save.connect(receive, sender=TeamAgent)
    try:
        triage.save()
    finally:
        post_save.disconnect(receive, sender=TeamAgent)

    assert inside == [True]
