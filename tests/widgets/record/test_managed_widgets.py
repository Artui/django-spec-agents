from __future__ import annotations

from collections.abc import Iterable

import pytest
from django.contrib.auth.models import AbstractBaseUser
from django.http import HttpRequest

from django_spec_agents import Managed, who_manages
from django_spec_agents.widgets.save_widget import save_widget
from django_spec_agents.widgets.types.widget_scope import WidgetScope
from django_spec_agents.widgets.widget_write_refused_error import WidgetWriteRefusedError
from tests.widgets.record.testapp.models import TeamPolicy, TeamWidget
from tests.widgets.record.utils import live, request_as

SHARED = WidgetScope.SHARED


class _ManagedPolicy(TeamPolicy):
    def managed(self, request: HttpRequest, row: TeamWidget) -> Managed | None:
        return Managed(by="Northwind") if row.scope == SHARED else None


class _AsyncManaged(TeamPolicy):
    async def managed(  # ty: ignore[invalid-method-override]
        self, request: HttpRequest, row: TeamWidget
    ) -> Managed | None:
        return Managed(by="Northwind")


class _WrittenInFull:
    """A policy that takes no default from `WidgetPolicy`, so it has no `managed` at all."""

    def visible(self, request: HttpRequest) -> Iterable[TeamWidget]:
        return TeamWidget.objects.all()

    def can_write(self, request: HttpRequest, widget: TeamWidget) -> bool:
        return True

    def new_widget(self, request: HttpRequest) -> TeamWidget:
        return TeamWidget(owner=request.user)


def test_the_hook_answers_who_manages_a_widget(member: AbstractBaseUser) -> None:
    policy, request = _ManagedPolicy(), request_as(member)
    shared = save_widget(policy, request, live("/total", "/note", scope=SHARED))
    own = save_widget(policy, request, live("/total", "/note"))

    assert who_manages(policy, request, shared) == Managed(by="Northwind")
    assert who_manages(policy, request, own) is None


def test_a_widget_policy_answers_nobody_unless_it_is_changed(member: AbstractBaseUser) -> None:
    request = request_as(member)

    assert TeamPolicy().managed(request, TeamWidget(owner=member)) is None
    assert who_manages(TeamPolicy(), request, TeamWidget(owner=member)) is None


def test_an_async_hook_labels_no_widget_and_is_logged(
    member: AbstractBaseUser,
    caplog: pytest.LogCaptureFixture,
    recwarn: pytest.WarningsRecorder,
) -> None:
    answer = who_manages(_AsyncManaged(), request_as(member), TeamWidget(owner=member))

    assert answer is None
    assert "_AsyncManaged.managed is async" in caplog.text
    assert [w for w in recwarn if "never awaited" in str(w.message)] == []


def test_a_widget_policy_that_is_no_subclass_has_ordinary_rows(member: AbstractBaseUser) -> None:
    assert who_manages(_WrittenInFull(), request_as(member), TeamWidget(owner=member)) is None


def test_a_managed_widget_is_saved_again_by_whoever_can_write_it_and_by_nobody_else(
    member: AbstractBaseUser, other: AbstractBaseUser
) -> None:
    policy = _ManagedPolicy()
    draft = live("/total", "/note", scope=SHARED)
    shared = save_widget(policy, request_as(member), draft)
    assert who_manages(policy, request_as(member), shared) is not None

    assert save_widget(policy, request_as(member), draft, shared).version == shared.version + 1
    with pytest.raises(WidgetWriteRefusedError):
        save_widget(policy, request_as(other), draft, shared)
