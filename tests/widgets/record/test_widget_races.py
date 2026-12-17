from __future__ import annotations

import threading
import time
from collections.abc import Callable

import pytest
from asgiref.sync import async_to_sync
from django.contrib.auth import get_user_model
from django.db import connection, transaction

from django_spec_agents import AgentDeps
from django_spec_agents.contrib.store.default_attachment_store import DefaultAttachmentStore
from django_spec_agents.contrib.store.models import StoredAttachment, WidgetAttachment
from django_spec_agents.contrib.store.utils import delete_unreferenced
from django_spec_agents.widgets.change_widget_scope import change_widget_scope
from django_spec_agents.widgets.save_widget import save_widget
from django_spec_agents.widgets.types.widget_scope import WidgetScope
from tests.contrib.store.rows import stored_attachment
from tests.widgets.record.testapp.models import TeamPolicy, TeamWidget
from tests.widgets.record.utils import live, request_as, snapshot

pytestmark = [
    pytest.mark.skipif(connection.vendor != "postgresql", reason="SQLite serialises its writers"),
    pytest.mark.django_db(transaction=True),
]


def _holding(work: Callable[[], None]) -> tuple[threading.Thread, list[BaseException]]:
    """A thread that runs `work`, closes its connection and keeps what `work` raised."""
    errors: list[BaseException] = []

    def run() -> None:
        try:
            work()
        except BaseException as error:
            errors.append(error)
        finally:
            connection.close()

    return threading.Thread(target=run), errors


def test_a_reference_landing_during_a_file_sweep_keeps_the_file() -> None:
    member = get_user_model().objects.create_user(username="m")
    owner = str(member.pk)
    row = stored_attachment("a1", owner_id=owner)
    widget = save_widget(TeamPolicy(), request_as(member), snapshot())
    started = threading.Event()

    def keep() -> None:
        with transaction.atomic():
            DefaultAttachmentStore()._keep_for_widget(widget, ["a1"], owner)
            started.set()
            time.sleep(1.0)

    thread, errors = _holding(keep)
    thread.start()
    assert started.wait(timeout=10)
    deletion = delete_unreferenced([row.pk])
    thread.join()

    assert (errors, deletion.rows) == ([], 0)
    assert StoredAttachment.objects.filter(pk=row.pk).exists()
    assert WidgetAttachment.objects.filter(attachment=row).exists()


def test_a_delete_holding_the_widget_gives_not_found_to_a_scope_change() -> None:
    member = get_user_model().objects.create_user(username="m")
    widget = save_widget(TeamPolicy(), request_as(member), live("/total", "/note"))
    started = threading.Event()

    def delete() -> None:
        with transaction.atomic():
            list(TeamWidget.objects.select_for_update().filter(pk=widget.pk))
            started.set()
            time.sleep(1.0)
            TeamWidget.objects.filter(pk=widget.pk).delete()

    thread, errors = _holding(delete)
    thread.start()
    assert started.wait(timeout=10)
    with pytest.raises(TeamWidget.DoesNotExist):
        async_to_sync(change_widget_scope)(
            TeamPolicy(),
            request_as(member),
            widget,
            WidgetScope.SHARED,
            toolsets=[],
            deps=AgentDeps(user=member),
        )
    thread.join()

    assert errors == []
