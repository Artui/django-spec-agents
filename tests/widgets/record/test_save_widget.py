from __future__ import annotations

import datetime
import subprocess
from dataclasses import replace
from typing import Any

import pytest
from asgiref.sync import async_to_sync
from django.contrib.auth.models import AbstractBaseUser, AnonymousUser
from django.db import connection, models, transaction
from django.http import HttpRequest
from django.utils import timezone

from django_spec_agents import AgentDeps
from django_spec_agents.widgets.compiler import compile_recipe
from django_spec_agents.widgets.invalid_widget_error import InvalidWidgetError
from django_spec_agents.widgets.recipe import RecipeEvaluator
from django_spec_agents.widgets.save_widget import save_widget
from django_spec_agents.widgets.types.widget_mode import WidgetMode
from django_spec_agents.widgets.types.widget_scope import WidgetScope
from django_spec_agents.widgets.widget_write_refused_error import WidgetWriteRefusedError
from tests.policy.audit.capturing_audit_logger import CapturingAuditLogger
from tests.widgets.compiler.utils import Writer, called, chat, draft, tools, user
from tests.widgets.record.testapp.models import TeamPolicy, TeamWidget
from tests.widgets.record.utils import CATALOG, DATA, drawn, live, recipe, request_as, snapshot

SHARED = WidgetScope.SHARED


class _SharesSnapshots(TeamPolicy):
    def allows_shared_snapshot(self, request: HttpRequest, widget: TeamWidget) -> bool:
        return request.user.is_staff and widget.scope == SHARED


class _OneScope(TeamPolicy):
    """Writes the rows of one scope alone, so the stored row and the result can differ."""

    def __init__(self, scope: WidgetScope) -> None:
        self.scope = scope

    def can_write(self, request: HttpRequest, widget: TeamWidget) -> bool:
        return widget.scope == self.scope


def test_a_snapshot_keeps_who_saved_it_and_when_and_has_no_recipe(
    member: AbstractBaseUser,
) -> None:
    before = timezone.now()
    save_widget(TeamPolicy(), request_as(member), snapshot())
    stored = TeamWidget.objects.get()

    assert (stored.mode, stored.recipe, stored.saved_by) == ("snapshot", None, member)
    assert before <= stored.saved_at <= timezone.now()
    assert stored.operations == drawn()


def test_a_live_widget_needs_a_recipe(member: AbstractBaseUser) -> None:
    with pytest.raises(InvalidWidgetError, match="needs a recipe"):
        save_widget(TeamPolicy(), request_as(member), replace(live("/total"), recipe=None))


def test_an_unbound_path_is_kept_personally_and_refused_shared(member: AbstractBaseUser) -> None:
    draft = live("/total", frozen=("/note",))
    kept = save_widget(TeamPolicy(), request_as(member), draft)

    assert kept.get_recipe() == recipe("/total", frozen=("/note",))
    with pytest.raises(InvalidWidgetError, match='cannot freeze "/note"') as refused:
        save_widget(TeamPolicy(), request_as(member), replace(draft, scope=SHARED))
    assert (refused.value.field, refused.value.code) == ("scope", "frozen_path")
    assert TeamWidget.objects.get() == kept


def test_a_live_widget_that_binds_nothing_stays_live(member: AbstractBaseUser) -> None:
    save_widget(TeamPolicy(), request_as(member), live(frozen=("",)))

    assert TeamWidget.objects.get().mode == WidgetMode.LIVE


def test_a_shared_snapshot_needs_the_policys_word(
    member: AbstractBaseUser, admin: AbstractBaseUser
) -> None:
    for policy, saver in [(TeamPolicy(), admin), (_SharesSnapshots(), member)]:
        with pytest.raises(WidgetWriteRefusedError, match="snapshot may not be shared"):
            save_widget(policy, request_as(saver), snapshot(SHARED))
    assert not TeamWidget.objects.exists()

    save_widget(_SharesSnapshots(), request_as(admin), snapshot(SHARED))

    assert TeamWidget.objects.get().saved_by == admin


def test_the_policy_is_not_asked_about_any_other_save(member: AbstractBaseUser) -> None:
    request = request_as(member)
    save_widget(TeamPolicy(), request, snapshot())
    save_widget(TeamPolicy(), request, live("/total", "/note", scope=SHARED))

    assert TeamWidget.objects.count() == 2


def test_each_viewer_sees_what_the_policy_shows(
    member: AbstractBaseUser, other: AbstractBaseUser, admin: AbstractBaseUser
) -> None:
    policy = TeamPolicy()
    own = save_widget(policy, request_as(member), live("/total", frozen=("/note",)))
    shared = save_widget(policy, request_as(admin), live("/total", "/note", scope=SHARED))

    assert list(policy.visible(request_as(member))) == [shared, own]
    assert list(policy.visible(request_as(other))) == [shared]


def test_the_policy_may_refuse_the_row_or_the_result(member: AbstractBaseUser) -> None:
    request = request_as(member)
    widget = save_widget(TeamPolicy(), request, live("/total", "/note"))
    share = live("/total", "/note", scope=SHARED, title="Shared")

    for policy in (_OneScope(WidgetScope.PERSONAL), _OneScope(SHARED)):
        with pytest.raises(WidgetWriteRefusedError, match="may not save"):
            save_widget(policy, request, share, widget)

    assert (widget.title, widget.scope) == ("Orders", "personal")
    assert TeamWidget.objects.get().title == "Orders"


def test_saving_again_writes_the_next_version_and_who_saved_it(
    member: AbstractBaseUser, admin: AbstractBaseUser
) -> None:
    first = save_widget(TeamPolicy(), request_as(member), live("/total", "/note", scope=SHARED))
    TeamWidget.objects.update(saved_at=timezone.now() - datetime.timedelta(days=9))
    first.refresh_from_db()
    draft = live("/total", "/note", scope=SHARED, title=" Again ")
    again = save_widget(TeamPolicy(), request_as(admin), draft, first)
    save_widget(TeamPolicy(), request_as(admin), draft, first)
    stored = TeamWidget.objects.get()

    assert (first.version, again.version, stored.version) == (1, 2, 3)
    assert (first.title, stored.title) == ("Orders", "Again")
    assert (stored.pk, stored.owner, stored.saved_by) == (first.pk, member, admin)
    assert timezone.now() - stored.saved_at < datetime.timedelta(hours=1)


def test_saving_again_keeps_the_mode(member: AbstractBaseUser) -> None:
    widget = save_widget(TeamPolicy(), request_as(member), live("/total", "/note"))

    with pytest.raises(InvalidWidgetError, match="mode cannot change"):
        save_widget(TeamPolicy(), request_as(member), snapshot(), widget)


def test_a_blank_title_is_refused(member: AbstractBaseUser) -> None:
    with pytest.raises(InvalidWidgetError) as refused:
        save_widget(TeamPolicy(), request_as(member), replace(snapshot(), title="  "))

    assert refused.value.field == "title"


def test_the_catalog_is_the_surfaces_own(member: AbstractBaseUser) -> None:
    assert save_widget(TeamPolicy(), request_as(member), snapshot()).catalog_id == CATALOG
    with pytest.raises(InvalidWidgetError) as refused:
        save_widget(TeamPolicy(), request_as(member), replace(snapshot(), operations=drawn()[1:]))
    assert refused.value.field == "operations"


class _Anyone(TeamPolicy):
    def __init__(self, owner: AbstractBaseUser) -> None:
        self.owner = owner

    def can_write(self, request: HttpRequest, widget: TeamWidget) -> bool:
        return True

    def new_widget(self, request: HttpRequest) -> TeamWidget:
        return TeamWidget(owner=self.owner, saved_by=self.owner)


def test_an_anonymous_save_names_nobody(member: AbstractBaseUser) -> None:
    for request in (request_as(AnonymousUser()), HttpRequest()):
        assert save_widget(_Anyone(member), request, snapshot()).saved_by is None


def test_saving_and_loading_start_no_child_and_evaluate_nothing(
    member: AbstractBaseUser, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("a recipe was evaluated")

    monkeypatch.setattr(subprocess, "Popen", refuse)
    monkeypatch.setattr(RecipeEvaluator, "evaluate", refuse)
    save_widget(TeamPolicy(), request_as(member), live("/total", "/note"))

    assert TeamWidget.objects.get().get_recipe() == recipe("/total", "/note")


def test_a_compiled_recipe_is_one_a_live_widget_takes(member: AbstractBaseUser) -> None:
    """Whatever the compile left frozen, the record's own cover check agrees with it."""
    orders = [{"id": 1}, {"id": 2}, {"id": 3}]
    writer = Writer(draft({"/total": "$count(calls.c1)"}))
    compiled = async_to_sync(compile_recipe)(
        chat(user("How many orders?"), called("list_orders", orders)),
        "render",
        DATA,
        model=writer.model,
        evaluator=RecipeEvaluator(),
        timezone="Europe/London",
        toolsets=[tools("list_orders")],
        deps=AgentDeps(user=member),
        audit_logger=CapturingAuditLogger(),
    )
    mine = replace(live(), recipe=compiled.recipe)

    widget = save_widget(TeamPolicy(), request_as(member), mine)

    assert (compiled.bound, compiled.frozen) == (["/total"], ["/note"])
    assert widget.get_recipe() == compiled.recipe
    with pytest.raises(InvalidWidgetError, match="cannot freeze"):
        save_widget(TeamPolicy(), request_as(member), replace(mine, scope=SHARED))


def test_a_stale_widget_whose_row_moved_to_another_owner_is_refused(
    member: AbstractBaseUser, other: AbstractBaseUser
) -> None:
    widget = save_widget(TeamPolicy(), request_as(member), live("/total", "/note"))
    TeamWidget.objects.update(owner=other)

    with pytest.raises(WidgetWriteRefusedError, match="may not save"):
        save_widget(TeamPolicy(), request_as(member), live("/total", "/note", title="Mine"), widget)

    stored = TeamWidget.objects.get()
    assert (stored.owner, stored.title, stored.version) == (other, "Orders", 1)
    assert (widget.owner, widget.title, widget.version) == (member, "Orders", 1)


def test_a_stale_widget_is_saved_over_the_row_as_it_is_now(
    member: AbstractBaseUser, admin: AbstractBaseUser
) -> None:
    widget = save_widget(TeamPolicy(), request_as(member), live("/total", "/note"))
    TeamWidget.objects.update(owner=admin)
    widget.owner = member

    save_widget(TeamPolicy(), request_as(admin), live("/total", "/note", title="Again"), widget)

    stored = TeamWidget.objects.get()
    assert (stored.owner, stored.title, stored.version) == (admin, "Again", 2)


def test_a_widget_whose_row_is_gone_is_refused(member: AbstractBaseUser) -> None:
    widget = save_widget(TeamPolicy(), request_as(member), live("/total", "/note"))
    TeamWidget.objects.all().delete()

    with pytest.raises(WidgetWriteRefusedError, match="may not save"):
        save_widget(TeamPolicy(), request_as(member), live("/total", "/note"), widget)

    assert not TeamWidget.objects.exists()


class _Watches(TeamPolicy):
    """Records how deep in transactions each `can_write` was asked."""

    def __init__(self) -> None:
        self.depths: list[int] = []

    def can_write(self, request: HttpRequest, widget: TeamWidget) -> bool:
        self.depths.append(len(connection.savepoint_ids))
        return super().can_write(request, widget)


def test_the_row_is_locked_and_judged_and_written_in_one_transaction(
    member: AbstractBaseUser, monkeypatch: pytest.MonkeyPatch
) -> None:
    widget = save_widget(TeamPolicy(), request_as(member), live("/total", "/note"))
    locked: list[bool] = []
    select = models.QuerySet.select_for_update

    def watch(self: models.QuerySet, *args: Any, **kwargs: Any) -> models.QuerySet:
        locked.append(True)
        return select(self, *args, **kwargs)

    monkeypatch.setattr(models.QuerySet, "select_for_update", watch)
    policy = _Watches()
    save_widget(policy, request_as(member), live("/total", "/note"), widget)
    save_widget(policy, request_as(member), live("/total", "/note"))

    assert locked == [True]
    assert policy.depths == [1, 1, 0]


def test_the_transaction_is_on_the_database_the_widget_came_from(
    member: AbstractBaseUser, monkeypatch: pytest.MonkeyPatch
) -> None:
    widget = save_widget(TeamPolicy(), request_as(member), live("/total", "/note"))
    usings: list[Any] = []
    atomic = transaction.atomic

    def watch(using: Any = None, **kwargs: Any) -> Any:
        usings.append(using)
        return atomic(using, **kwargs)

    monkeypatch.setattr(transaction, "atomic", watch)
    save_widget(TeamPolicy(), request_as(member), live("/total", "/note"), widget)

    assert usings == [widget._state.db] == ["default"]


class _ReplicaForQueries:
    """Sends every query to a database that is not there, but a write of an instance home."""

    def db_for_read(self, model: type[models.Model], **hints: Any) -> str:
        return "replica"

    def db_for_write(self, model: type[models.Model], **hints: Any) -> str:
        instance = hints.get("instance")
        return "replica" if instance is None else instance._state.db


def test_the_row_is_read_from_the_database_the_widget_came_from(
    member: AbstractBaseUser, settings: Any
) -> None:
    widget = save_widget(TeamPolicy(), request_as(member), live("/total", "/note"))
    settings.DATABASE_ROUTERS = [_ReplicaForQueries()]

    saved = save_widget(TeamPolicy(), request_as(member), live("/total", "/note"), widget)

    assert saved.version == 2
