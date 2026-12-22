from __future__ import annotations

import sqlite3
from collections.abc import Callable, Iterator
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from asgiref.sync import async_to_sync
from django.contrib.auth import get_user_model
from django.contrib.auth.models import AbstractBaseUser
from django.db import connections, models

from django_spec_agents import AgentDeps
from django_spec_agents.widgets.change_widget_scope import change_widget_scope
from django_spec_agents.widgets.invalid_widget_error import InvalidWidgetError
from django_spec_agents.widgets.recipe import dump_recipe
from django_spec_agents.widgets.save_widget import save_widget
from django_spec_agents.widgets.types.widget_scope import WidgetScope
from django_spec_agents.widgets.widget_write_refused_error import WidgetWriteRefusedError
from tests.widgets.record.testapp.models import TeamPolicy, TeamWidget
from tests.widgets.record.utils import live, recipe, request_as

SHARED, PERSONAL = WidgetScope.SHARED, WidgetScope.PERSONAL

# The copy between the two files is SQLite's own, so these stay out of the PostgreSQL run.
pytestmark = pytest.mark.django_db(transaction=True)


class _ReadsTheSecond:
    """Reads widgets from the second database and writes them to the first."""

    def db_for_read(self, model: type[models.Model], **hints: Any) -> str | None:
        return "second" if model is TeamWidget else None

    def db_for_write(self, model: type[models.Model], **hints: Any) -> str | None:
        return "default" if model is TeamWidget else None

    def allow_relation(self, obj1: models.Model, obj2: models.Model, **hints: Any) -> bool:
        return True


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


@pytest.fixture
def locks(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, bool]]:
    """Each row lock asked for: its database, and whether a transaction was open on it."""
    asked: list[tuple[str, bool]] = []
    select = models.QuerySet.select_for_update

    def watch(self: models.QuerySet, *args: Any, **kwargs: Any) -> models.QuerySet:
        asked.append((self.db, connections[self.db].in_atomic_block))
        return select(self, *args, **kwargs)

    monkeypatch.setattr(models.QuerySet, "select_for_update", watch)
    return asked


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
    locks: list[tuple[str, bool]],
) -> None:
    _saved(member, before)
    copy_to_second()
    settings.DATABASE_ROUTERS = [_ReadsTheSecond()]
    widget = TeamWidget.objects.get()
    locks.clear()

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


def _save_over(user: AbstractBaseUser, widget: TeamWidget) -> TeamWidget:
    return save_widget(TeamPolicy(), request_as(user), live("/total", "/note", title="New"), widget)


def _row_on(database: str) -> tuple[str, int]:
    row = TeamWidget.objects.using(database).get()
    return row.title, row.version


def test_a_widget_read_from_a_replica_is_saved_over_on_the_write_database(
    member: AbstractBaseUser,
    copy_to_second: Callable[[], None],
    settings: Any,
    locks: list[tuple[str, bool]],
) -> None:
    _saved(member)
    copy_to_second()
    settings.DATABASE_ROUTERS = [_ReadsTheSecond()]
    widget = TeamWidget.objects.get()
    locks.clear()

    saved = _save_over(member, widget)

    assert locks == [("default", True)]
    assert (_row_on("default"), _row_on("second")) == (("New", 2), ("Orders", 1))
    assert (saved.version, saved._state.db) == (2, "default")
    assert (widget.title, widget.version, widget._state.db) == ("Orders", 1, "second")


def test_a_widget_deleted_since_the_replica_was_copied_is_not_saved_over(
    member: AbstractBaseUser, copy_to_second: Callable[[], None], settings: Any
) -> None:
    _saved(member)
    copy_to_second()
    TeamWidget.objects.all().delete()
    settings.DATABASE_ROUTERS = [_ReadsTheSecond()]
    lagging = TeamWidget.objects.get()

    with pytest.raises(WidgetWriteRefusedError):
        _save_over(member, lagging)

    assert not TeamWidget.objects.using("default").exists()


def test_a_save_over_lands_on_the_database_that_was_locked(
    member: AbstractBaseUser, copy_to_second: Callable[[], None], settings: Any
) -> None:
    _saved(member)
    copy_to_second()
    settings.DATABASE_ROUTERS = [_WritesByTheRow()]

    _save_over(member, TeamWidget.objects.get())

    assert (_row_on("default"), _row_on("second")) == (("New", 2), ("Orders", 1))


def test_a_widget_read_from_a_database_no_router_names_is_saved_over_there(
    member: AbstractBaseUser, copy_to_second: Callable[[], None]
) -> None:
    _saved(member)
    copy_to_second()
    # Django relates objects of one database alone, so the user is read from the widget's.
    there = get_user_model().objects.using("second").get(pk=member.pk)

    _save_over(there, TeamWidget.objects.using("second").get())

    assert (_row_on("default"), _row_on("second")) == (("Orders", 1), ("New", 2))


def _freeze_the_note_on(database: str) -> None:
    frozen = dump_recipe(recipe("/total", frozen=("/note",)))
    TeamWidget.objects.using(database).update(recipe=frozen)


def test_a_partial_save_is_checked_against_the_write_database_not_the_replica(
    member: AbstractBaseUser, copy_to_second: Callable[[], None], settings: Any
) -> None:
    _saved(member)
    copy_to_second()
    _freeze_the_note_on("default")
    settings.DATABASE_ROUTERS = [_ReadsTheSecond()]
    lagging = TeamWidget.objects.get()
    lagging.scope = SHARED

    with pytest.raises(InvalidWidgetError, match='cannot freeze "/note"'):
        lagging.save(update_fields=["scope"])

    assert _scope_on("default") == PERSONAL


def test_a_save_that_names_its_database_is_checked_against_that_one(
    member: AbstractBaseUser, copy_to_second: Callable[[], None]
) -> None:
    _saved(member)
    copy_to_second()
    _freeze_the_note_on("second")
    widget = TeamWidget.objects.get()
    widget.scope = SHARED

    with pytest.raises(InvalidWidgetError, match='cannot freeze "/note"'):
        widget.save(using="second", update_fields=["scope"])

    assert _scope_on("second") == PERSONAL
