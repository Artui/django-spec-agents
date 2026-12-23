from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from django.apps import apps
from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import connection
from django.db.migrations.autodetector import MigrationAutodetector
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.operations import AddField, RemoveField
from django.db.migrations.questioner import MigrationQuestioner
from django.db.migrations.state import ProjectState
from django.test import override_settings

APP = "routines_migrated"
BEFORE, AFTER = (APP, "0001_initial"), (APP, "0002_routine_requester_and_actor")

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture(autouse=True)
def installed() -> Iterator[None]:
    with override_settings(INSTALLED_APPS=[*settings.INSTALLED_APPS, "tests.routines.migrated"]):
        yield
        _migrate((APP, None))


def _migrate(target: tuple[str, str | None]) -> Any:
    return MigrationExecutor(connection).migrate([target]).apps


def _stored(model: Any, user: Any, name: str) -> Any:
    return model.objects.create(
        name=name,
        agent_id="assistant",
        prompt="What is overdue?",
        schedule={"kind": "interval", "every_hours": 6},
        timezone="UTC",
        principal_id=user.pk,
    )


class _SaysRenamed(MigrationQuestioner):
    def ask_rename(self, *asked: Any) -> bool:
        raise AssertionError("makemigrations never asks")  # pragma: no cover


def _changes(migration: tuple[str, str]) -> list[Any]:
    state = MigrationExecutor(connection).loader.project_state(migration)
    found = MigrationAutodetector(state, ProjectState.from_apps(apps), _SaysRenamed())
    changes = found.changes(MigrationExecutor(connection).loader.graph, trim_to_apps={APP})
    return [op for migration in changes.get(APP, ()) for op in migration.operations]


def test_the_migration_keeps_each_principal_as_the_requester() -> None:
    ana, bo = (get_user_model().objects.create_user(username=name) for name in ("ana", "bo"))
    old = _migrate(BEFORE).get_model(APP, "Routine")
    kept = {_stored(old, user, user.username).pk: user.pk for user in (ana, bo, ana)}

    _migrate(AFTER)

    rows = apps.get_model(APP, "Routine").objects.order_by("pk")
    assert {row.pk: row.requester_id for row in rows} == kept
    assert {row.get_chain() for row in rows} == {(("user", str(u.pk)),) for u in (ana, bo)}


def test_the_migration_is_all_the_model_owes() -> None:
    assert _changes(AFTER) == []


def test_makemigrations_would_drop_the_principal_instead() -> None:
    changes = _changes(BEFORE)

    assert [op.name for op in changes if isinstance(op, RemoveField)] == ["principal"]
    assert {op.name for op in changes if isinstance(op, AddField)} == {"requester", "actor"}
