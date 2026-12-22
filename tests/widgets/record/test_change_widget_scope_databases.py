from __future__ import annotations

import sqlite3
from collections.abc import Callable, Iterator
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from asgiref.sync import async_to_sync
from django.contrib.auth.models import AbstractBaseUser
from django.db import connections, models

from django_spec_agents import AgentDeps
from django_spec_agents.widgets.change_widget_scope import change_widget_scope
from django_spec_agents.widgets.save_widget import save_widget
from django_spec_agents.widgets.types.widget_scope import WidgetScope
from tests.widgets.record.testapp.models import TeamPolicy, TeamWidget
from tests.widgets.record.utils import live, request_as

SHARED, PERSONAL = WidgetScope.SHARED, WidgetScope.PERSONAL

# The copy between the two files is SQLite's own, so these stay out of the PostgreSQL run.
pytestmark = pytest.mark.django_db(transaction=True)


class _ReadsTheSecond:
    """Reads widgets from the second database and writes them to the first."""

    def db_for_read(self, model: type[models.Model], **hints: Any) -> str | None:
        return "second" if model is TeamWidget else None

    def db_for_write(self, model: type[models.Model], **hints: Any) -> str | None:
        return "default" if model is TeamWidget else None


class _WritesByTheRow(_ReadsTheSecond):
    """Names the second database for writing a row that was read from the first."""

    def db_for_write(self, model: type[models.Model], **hints: Any) -> str | None:
        row = hints.get("instance")
        return "second" if row is not None and row._state.db == "default" else "default"


@pytest.fixture
def copy_to_second(tmp_path: Path) -> Iterator[Callable[[], None]]:
    path = tmp_path / "second.sqlite3"
    connections.settings["second"] = {**connections.settings["default"], "NAME": str(path)}

    def copy() -> None:
        first = connections["default"].settings_dict["NAME"]
        with closing(sqlite3.connect(first)) as source, closing(sqlite3.connect(path)) as target:
            source.backup(target)
        # Opened here because Django's test case refuses to open an alias it did not set up.
        connections["second"].connect()

    yield copy
    connections["second"].close()
    del connections["second"]
    del connections.settings["second"]


def _saved(user: AbstractBaseUser, scope: WidgetScope = PERSONAL) -> None:
    widget = save_widget(TeamPolicy(), request_as(user), live("/total", "/note"))
    TeamWidget.objects.filter(pk=widget.pk).update(scope=scope)


def _change(user: AbstractBaseUser, widget: TeamWidget, scope: WidgetScope) -> TeamWidget:
    return async_to_sync(change_widget_scope)(
        TeamPolicy(), request_as(user), widget, scope, toolsets=[], deps=AgentDeps(user=user)
    )


def _scope_on(database: str) -> str:
    return TeamWidget.objects.using(database).get().scope


@pytest.mark.parametrize(
    ("before", "after"), [(PERSONAL, SHARED), (SHARED, PERSONAL)], ids=["share", "take-back"]
)
def test_a_widget_read_from_a_replica_is_locked_and_written_on_the_write_database(
    before: WidgetScope,
    after: WidgetScope,
    member: AbstractBaseUser,
    copy_to_second: Callable[[], None],
    settings: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _saved(member, before)
    copy_to_second()
    settings.DATABASE_ROUTERS = [_ReadsTheSecond()]
    widget = TeamWidget.objects.get()
    locks: list[tuple[str, bool]] = []
    select = models.QuerySet.select_for_update

    def watch(self: models.QuerySet, *args: Any, **kwargs: Any) -> models.QuerySet:
        locks.append((self.db, connections[self.db].in_atomic_block))
        return select(self, *args, **kwargs)

    monkeypatch.setattr(models.QuerySet, "select_for_update", watch)

    changed = _change(member, widget, after)

    assert (_scope_on("default"), _scope_on("second")) == (after, before)
    assert locks == [("default", True)]
    assert (changed.scope, changed._state.db) == (after, "default")
    assert (widget.scope, widget._state.db) == (before, "second")


def test_a_replica_that_lags_does_not_answer_for_the_row(
    member: AbstractBaseUser, copy_to_second: Callable[[], None], settings: Any
) -> None:
    _saved(member)
    copy_to_second()
    TeamWidget.objects.update(scope=SHARED)
    settings.DATABASE_ROUTERS = [_ReadsTheSecond()]
    lagging = TeamWidget.objects.get()
    assert lagging.scope == PERSONAL

    _change(member, lagging, PERSONAL)

    assert _scope_on("default") == PERSONAL


def test_the_write_lands_on_the_database_that_was_locked(
    member: AbstractBaseUser, copy_to_second: Callable[[], None], settings: Any
) -> None:
    _saved(member)
    copy_to_second()
    settings.DATABASE_ROUTERS = [_WritesByTheRow()]

    _change(member, TeamWidget.objects.get(), SHARED)

    assert (_scope_on("default"), _scope_on("second")) == (SHARED, PERSONAL)


def test_a_widget_read_from_a_database_no_router_names_is_changed_there(
    member: AbstractBaseUser, copy_to_second: Callable[[], None]
) -> None:
    _saved(member)
    copy_to_second()

    _change(member, TeamWidget.objects.using("second").get(), SHARED)

    assert (_scope_on("default"), _scope_on("second")) == (PERSONAL, SHARED)
