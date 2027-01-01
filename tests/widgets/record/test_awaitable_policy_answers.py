from __future__ import annotations

from typing import Any

import pytest
from asgiref.sync import async_to_sync
from django.contrib.auth.models import AbstractBaseUser
from django.http import HttpRequest

from django_spec_agents import AgentDeps
from django_spec_agents.widgets.change_widget_scope import change_widget_scope
from django_spec_agents.widgets.invalid_widget_error import InvalidWidgetError
from django_spec_agents.widgets.save_widget import save_widget
from django_spec_agents.widgets.types.widget_draft import WidgetDraft
from django_spec_agents.widgets.types.widget_scope import WidgetScope
from django_spec_agents.widgets.widget_write_refused_error import WidgetWriteRefusedError
from tests.widgets.record.testapp.models import TeamPolicy, TeamWidget
from tests.widgets.record.utils import live, request_as, snapshot

# `change_widget_scope` writes through `sync_to_async`.
pytestmark = pytest.mark.django_db(transaction=True)

SHARED, PERSONAL = WidgetScope.SHARED, WidgetScope.PERSONAL


async def _yes() -> bool:
    return True


class _AsyncWrite(TeamPolicy):
    async def can_write(self, request: HttpRequest, widget: TeamWidget) -> bool:
        return True


class _AsyncWriteOfShared(TeamPolicy):
    """Sync for the stored personal row, so only the question about the result is awaitable."""

    def can_write(self, request: HttpRequest, widget: TeamWidget) -> Any:
        return _yes() if widget.scope == SHARED else True


class _AsyncSharedSnapshot(TeamPolicy):
    async def allows_shared_snapshot(self, request: HttpRequest, widget: TeamWidget) -> bool:
        return True


class _AsyncKeepsViewer(TeamPolicy):
    async def keeps_viewer(self, request: HttpRequest, widget: TeamWidget) -> bool:
        return True


def _never_awaited(recwarn: pytest.WarningsRecorder) -> list[str]:
    return [str(w.message) for w in recwarn if "never awaited" in str(w.message)]


@pytest.mark.parametrize(
    ("policy", "draft", "message"),
    [
        (_AsyncWrite, live("/total", "/note"), "may not save the widget"),
        (_AsyncSharedSnapshot, snapshot(SHARED), "A snapshot may not be shared here"),
    ],
)
def test_an_awaitable_answer_saves_nothing(
    member: AbstractBaseUser,
    recwarn: pytest.WarningsRecorder,
    policy: type[TeamPolicy],
    draft: WidgetDraft,
    message: str,
) -> None:
    with pytest.raises(WidgetWriteRefusedError, match=message):
        save_widget(policy(), request_as(member), draft)
    assert not TeamWidget.objects.exists()
    assert _never_awaited(recwarn) == []


REFUSED = WidgetWriteRefusedError
UNSCOPED = "may not change the widget's scope"
PERSONAL_DRAFT = live("/total", "/note")
SHARED_DRAFT = live("/total", "/note", scope=SHARED)


@pytest.mark.parametrize(
    ("policy", "draft", "scope", "error", "message"),
    [
        (_AsyncWrite, PERSONAL_DRAFT, PERSONAL, REFUSED, UNSCOPED),
        (_AsyncWriteOfShared, PERSONAL_DRAFT, SHARED, REFUSED, UNSCOPED),
        (_AsyncSharedSnapshot, snapshot(), SHARED, REFUSED, "may not be shared"),
        (_AsyncKeepsViewer, SHARED_DRAFT, PERSONAL, InvalidWidgetError, "delete it instead"),
    ],
)
def test_an_awaitable_answer_changes_no_scope(
    member: AbstractBaseUser,
    recwarn: pytest.WarningsRecorder,
    policy: type[TeamPolicy],
    draft: WidgetDraft,
    scope: WidgetScope,
    error: type[Exception],
    message: str,
) -> None:
    class _MaySave(TeamPolicy):
        def allows_shared_snapshot(self, request: HttpRequest, widget: TeamWidget) -> bool:
            return True

    widget = save_widget(_MaySave(), request_as(member), draft)

    with pytest.raises(error, match=message):
        async_to_sync(change_widget_scope)(
            policy(),
            request_as(member),
            widget,
            scope,
            toolsets=(),
            deps=AgentDeps(user=member),
        )
    assert TeamWidget.objects.get().scope == draft.scope
    assert _never_awaited(recwarn) == []
