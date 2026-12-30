from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta
from io import StringIO
from typing import Any

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import AbstractBaseUser
from django.core.files.storage import default_storage
from django.core.management import call_command
from django.db import connections, models, transaction
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from django_spec_agents.contrib.store.default_attachment_store import DefaultAttachmentStore
from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.contrib.store.models import StoredAttachment, WidgetAttachment
from django_spec_agents.contrib.store.utils import orphaned_widget_links
from django_spec_agents.persistence.types.conversation import Conversation
from django_spec_agents.widgets.save_widget import save_widget
from django_spec_agents.widgets.types.widget_scope import WidgetScope
from tests.contrib.store.reads_elsewhere import ReadsElsewhere
from tests.contrib.store.rows import stored_attachment
from tests.widgets.record.testapp.models import TeamPolicy, TeamWidget, TeamWidgetProxy
from tests.widgets.record.utils import live, request_as, snapshot

pytestmark = pytest.mark.django_db


@pytest.fixture
def member(db: None) -> AbstractBaseUser:
    return get_user_model().objects.create_user(username="member")


@pytest.fixture
def commits(
    django_capture_on_commit_callbacks: Callable[..., Any],
) -> Callable[..., Any]:
    return lambda: django_capture_on_commit_callbacks(execute=True)


def _owner(user: AbstractBaseUser) -> str:
    return str(user.pk)


def _widget(user: AbstractBaseUser, *attachment_ids: str) -> TeamWidget:
    """A widget the member saved, recorded as showing ``attachment_ids``."""
    request = request_as(user)
    widget = save_widget(TeamPolicy(), request, snapshot())
    DefaultAttachmentStore().keep_for_widget(widget, attachment_ids, request=request)
    return widget


def _delete(widget: TeamWidget) -> None:
    """Delete ``widget`` as a host deletes one: its files released first, in one transaction."""
    with transaction.atomic():
        DefaultAttachmentStore().release_widget(widget)
        widget.delete()


def _prune(*args: str) -> str:
    out = StringIO()
    call_command("agent_store_prune_attachments", *args, stdout=out)
    return out.getvalue()


def _conversation(owner_id: str, *attachment_ids: str, thread_id: str = "t1") -> None:
    message = {
        "id": "u1",
        "role": "user",
        "content": "look at this",
        "attachments": [{"id": attachment_id} for attachment_id in attachment_ids],
    }
    conversation = Conversation(thread_id=thread_id, messages=[message], owner_id=owner_id)
    DefaultConversationStore()._store(conversation, owner_id)


def _kept(row: StoredAttachment) -> bool:
    exists = StoredAttachment.objects.filter(pk=row.pk).exists()
    assert exists is default_storage.exists(row.file.name)
    return exists


def test_deleting_a_conversation_keeps_a_file_a_saved_widget_shows(
    member: AbstractBaseUser, commits: Callable[..., Any]
) -> None:
    owner = _owner(member)
    row = stored_attachment("a1", owner_id=owner)
    _conversation(owner, "a1")
    _widget(member, "a1")

    with commits():
        DefaultConversationStore()._remove("t1", owner)

    assert _kept(row)


def test_deleting_the_last_widget_deletes_a_file_no_conversation_uses(
    member: AbstractBaseUser, commits: Callable[..., Any]
) -> None:
    owner = _owner(member)
    row = stored_attachment("a1", owner_id=owner)
    _conversation(owner, "a1")
    widget = _widget(member, "a1")
    with commits():
        DefaultConversationStore()._remove("t1", owner)

    with commits():
        _delete(widget)

    assert not _kept(row)
    assert not WidgetAttachment.objects.exists()


@pytest.mark.parametrize(
    "delete",
    [
        pytest.param(lambda widget: widget.delete(), id="instance"),
        pytest.param(lambda widget: TeamWidget.objects.filter(pk=widget.pk).delete(), id="query"),
        pytest.param(lambda widget: widget.owner.delete(), id="cascade"),
    ],
)
def test_a_widget_deleted_without_its_release_frees_its_file_at_the_next_prune(
    member: AbstractBaseUser, delete: Callable[[TeamWidget], Any]
) -> None:
    owner = _owner(member)
    row = stored_attachment("a1", owner_id=owner)
    shown = stored_attachment("a2", owner_id=owner)
    widget = _widget(member, "a1", "a2")
    _conversation(owner, "a2")
    StoredAttachment.objects.update(created_at=timezone.now() - timedelta(days=3))
    delete(widget)
    assert _kept(row)

    previewed = _prune("--dry-run")
    output = _prune()

    assert "Would release 2 file reference(s)" in previewed
    assert "Would delete 1 attachment row(s)" in previewed
    assert "Released 2 file reference(s)" in output
    assert not _kept(row)
    assert _kept(shown)
    assert not WidgetAttachment.objects.exists()


def test_a_reference_whose_widget_model_is_gone_is_released_by_the_prune(
    member: AbstractBaseUser,
) -> None:
    row = stored_attachment("a1", owner_id=_owner(member))
    WidgetAttachment.objects.create(widget_key="gone_app.widget:1", attachment=row)
    StoredAttachment.objects.update(created_at=timezone.now() - timedelta(days=3))

    output = _prune()

    assert "Released 1 file reference(s)" in output
    assert not _kept(row)


def test_a_widget_its_default_manager_hides_is_not_taken_for_deleted(
    member: AbstractBaseUser, monkeypatch: pytest.MonkeyPatch
) -> None:
    row = stored_attachment("a1", owner_id=_owner(member))
    _widget(member, "a1")
    StoredAttachment.objects.update(created_at=timezone.now() - timedelta(days=3))
    hiding = _HidesEverything()
    hiding.model = TeamWidget
    monkeypatch.setitem(TeamWidget._meta.__dict__, "default_manager", hiding)

    output = _prune()

    assert "Released" not in output
    assert _kept(row)


class _HidesEverything(models.Manager):
    def get_queryset(self) -> models.QuerySet:
        return super().get_queryset().none()


def test_deleting_a_widget_keeps_a_file_another_widget_or_a_conversation_shows(
    member: AbstractBaseUser, commits: Callable[..., Any]
) -> None:
    owner = _owner(member)
    shared = stored_attachment("a1", owner_id=owner)
    talked = stored_attachment("a2", owner_id=owner)
    _conversation(owner, "a2")
    first = _widget(member, "a1", "a2")
    _widget(member, "a1")

    with commits():
        _delete(first)

    assert _kept(shared)
    assert _kept(talked)


def test_deleting_the_last_conversation_deletes_a_file_no_widget_shows(
    member: AbstractBaseUser, commits: Callable[..., Any]
) -> None:
    owner = _owner(member)
    row = stored_attachment("a1", owner_id=owner)
    shown = stored_attachment("a2", owner_id=owner)
    _conversation(owner, "a1", "a2")
    _widget(member, "a2")

    with commits():
        DefaultConversationStore()._remove("t1", owner)

    assert not _kept(row)
    assert _kept(shown)


def test_deleting_a_widget_that_shows_no_file_deletes_none(
    member: AbstractBaseUser, commits: Callable[..., Any]
) -> None:
    row = stored_attachment("a1", owner_id=_owner(member))
    widget = _widget(member)

    with commits() as callbacks:
        _delete(widget)

    assert callbacks == []
    assert _kept(row)


def test_a_rolled_back_widget_delete_keeps_its_file_and_reference(
    member: AbstractBaseUser, commits: Callable[..., Any]
) -> None:
    owner = _owner(member)
    row = stored_attachment("a1", owner_id=owner)
    widget = _widget(member, "a1")

    with commits(), pytest.raises(RuntimeError), transaction.atomic():
        _delete(widget)
        raise RuntimeError

    assert _kept(row)
    assert WidgetAttachment.objects.filter(attachment=row).exists()


def test_saving_again_replaces_the_files_a_widget_shows(
    member: AbstractBaseUser, commits: Callable[..., Any]
) -> None:
    owner = _owner(member)
    dropped = stored_attachment("a1", owner_id=owner)
    talked = stored_attachment("a2", owner_id=owner)
    added = stored_attachment("a3", owner_id=owner)
    _conversation(owner, "a2")
    widget = _widget(member, "a1", "a2")

    with commits():
        recorded = DefaultAttachmentStore().keep_for_widget(
            widget, ["a3", "a3"], request=request_as(member)
        )

    assert recorded == ["a3"]
    assert not _kept(dropped)
    assert _kept(talked)
    assert list(WidgetAttachment.objects.values_list("attachment", flat=True)) == [added.pk]


def test_another_owners_file_and_an_unknown_id_are_not_recorded(
    member: AbstractBaseUser, commits: Callable[..., Any]
) -> None:
    theirs = stored_attachment("a1", owner_id="someone-else")
    widget = save_widget(TeamPolicy(), request_as(member), snapshot())

    recorded = DefaultAttachmentStore().keep_for_widget(
        widget, ["a1", "missing"], request=request_as(member)
    )

    assert recorded == []
    assert not WidgetAttachment.objects.exists()
    _conversation("someone-else", "a1")
    with commits():
        DefaultConversationStore()._remove("t1", "someone-else")
    assert not _kept(theirs)


def test_an_unsaved_widget_is_refused(member: AbstractBaseUser) -> None:
    with pytest.raises(ValueError, match="Save the widget"):
        DefaultAttachmentStore().keep_for_widget(
            TeamWidget(owner=member), ["a1"], request=request_as(member)
        )
    with pytest.raises(ValueError, match="before deleting it"):
        DefaultAttachmentStore().release_widget(TeamWidget(owner=member))


@pytest.mark.parametrize(
    ("args", "verb"), [((), "Deleted"), (("--dry-run",), "Would delete")], ids=["run", "dry"]
)
def test_pruning_keeps_an_old_file_only_a_widget_shows(
    member: AbstractBaseUser, args: tuple[str, ...], verb: str
) -> None:
    owner = _owner(member)
    shown = stored_attachment("a1", owner_id=owner)
    stored_attachment("a2", owner_id=owner)
    _widget(member, "a1")
    StoredAttachment.objects.update(created_at=timezone.now() - timedelta(days=3))
    out = StringIO()

    call_command("agent_store_prune_attachments", *args, stdout=out)

    assert f"{verb} 1 attachment row(s)" in out.getvalue()
    assert _kept(shown)


@pytest.mark.parametrize("staff_keeps", [[], ["s1"]], ids=["nothing", "their own file"])
def test_a_staff_save_of_a_shared_widget_keeps_the_files_its_owner_showed(
    member: AbstractBaseUser, commits: Callable[..., Any], staff_keeps: list[str]
) -> None:
    owner = _owner(member)
    staff = get_user_model().objects.create_user(username="staff", is_staff=True)
    theirs = stored_attachment("a1", owner_id=owner)
    stored_attachment("s1", owner_id=_owner(staff))
    shared = live("/total", "/note", scope=WidgetScope.SHARED)
    widget = save_widget(TeamPolicy(), request_as(member), shared)
    DefaultAttachmentStore().keep_for_widget(widget, ["a1"], request=request_as(member))

    with commits():
        again = save_widget(TeamPolicy(), request_as(staff), shared, widget)
        DefaultAttachmentStore().keep_for_widget(again, staff_keeps, request=request_as(staff))

    assert _kept(theirs)
    assert WidgetAttachment.objects.filter(attachment=theirs).exists()


@pytest.mark.parametrize(
    ("keep_with", "delete_with"),
    [
        pytest.param(TeamWidget, TeamWidgetProxy, id="kept as the model, deleted as the proxy"),
        pytest.param(TeamWidgetProxy, TeamWidgetProxy, id="kept and deleted as the proxy"),
        pytest.param(TeamWidgetProxy, TeamWidget, id="kept as the proxy, deleted as the model"),
    ],
)
def test_a_proxy_and_its_model_name_one_widget_for_its_files(
    member: AbstractBaseUser,
    commits: Callable[..., Any],
    keep_with: type[TeamWidget],
    delete_with: type[TeamWidget],
) -> None:
    owner = _owner(member)
    row = stored_attachment("a1", owner_id=owner)
    widget = save_widget(TeamPolicy(), request_as(member), snapshot())
    DefaultAttachmentStore().keep_for_widget(
        keep_with.objects.get(pk=widget.pk), ["a1"], request=request_as(member)
    )

    with commits():
        _delete(delete_with.objects.get(pk=widget.pk))

    assert not _kept(row)
    assert not WidgetAttachment.objects.exists()


class _WidgetsElsewhere(ReadsElsewhere):
    """Writes the widget rows to another alias than their file links."""

    def db_for_write(self, model: Any, **hints: Any) -> str:
        return "routed" if model is TeamWidget else "default"


def test_saving_again_reads_the_files_it_drops_on_the_database_it_writes(
    member: AbstractBaseUser, commits: Callable[..., Any]
) -> None:
    dropped = stored_attachment("a1", owner_id=_owner(member))
    still_shown = stored_attachment("a2", owner_id=_owner(member))
    widget = _widget(member, "a1", "a2")

    with override_settings(DATABASE_ROUTERS=[ReadsElsewhere()]), commits():
        DefaultAttachmentStore().keep_for_widget(widget, ["a2"], request=request_as(member))

    assert (_kept(dropped), _kept(still_shown)) == (False, True)


def test_releasing_a_widget_reads_its_files_on_the_database_it_writes(
    member: AbstractBaseUser, commits: Callable[..., Any]
) -> None:
    row = stored_attachment("a1", owner_id=_owner(member))
    widget = _widget(member, "a1")

    with override_settings(DATABASE_ROUTERS=[ReadsElsewhere()]), commits():
        DefaultAttachmentStore().release_widget(widget)

    assert not _kept(row)


def test_orphaned_links_are_judged_on_the_database_they_are_written_to(
    member: AbstractBaseUser,
) -> None:
    row = stored_attachment("a1", owner_id=_owner(member))
    _widget(member, "a1")
    gone = WidgetAttachment.objects.create(widget_key="testapp.teamwidget:0", attachment=row)

    with override_settings(DATABASE_ROUTERS=[ReadsElsewhere()]):
        assert orphaned_widget_links() == [gone.pk]


@pytest.mark.django_db(transaction=True, databases=["default", "routed"])
def test_a_widget_row_is_asked_about_on_its_own_models_write_database(
    member: AbstractBaseUser,
) -> None:
    stored_attachment("a1", owner_id=_owner(member))
    _widget(member, "a1")

    routers = override_settings(DATABASE_ROUTERS=[_WidgetsElsewhere()])
    with routers, CaptureQueriesContext(connections["routed"]) as widgets:
        assert orphaned_widget_links() == []

    (query,) = widgets.captured_queries
    assert TeamWidget._meta.db_table in query["sql"]
