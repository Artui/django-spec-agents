from __future__ import annotations

from collections.abc import Collection
from functools import partial
from typing import Any

from django.db import router, transaction
from django.db.models import F, Model, QuerySet
from django.db.models.functions import Left
from django.http import HttpRequest
from django.utils import timezone

from django_spec_agents.contrib.store.delete_thread_records import delete_thread_records
from django_spec_agents.contrib.store.models import (
    StoredAttachment,
    StoredConversation,
    StoredMessage,
)
from django_spec_agents.contrib.store.reconcile_conversation_attachments import (
    reconcile_conversation_attachments,
)
from django_spec_agents.contrib.store.utils import (
    check_column_widths,
    delete_unreferenced,
    message_digest,
    unkey_thread,
)
from django_spec_agents.named_agents.utils import ask_steward_valid
from django_spec_agents.persistence.model_conversation_store import ModelConversationStore
from django_spec_agents.persistence.types.child_lineage_record import ChildLineageRecord
from django_spec_agents.persistence.types.conversation import Conversation
from django_spec_agents.persistence.types.conversation_meta import (
    ConversationMeta,
    ConversationMetaList,
)
from django_spec_agents.persistence.types.thread_ref import ThreadRef
from django_spec_agents.persistence.utils import (
    DEFAULT_TITLE,
    derive_preview,
    derive_title,
    owner_id_for,
)
from django_spec_agents.types.agent_principal_kind import AGENT_PRINCIPAL_KIND
from django_spec_agents.types.user_principal_kind import USER_PRINCIPAL_KIND
from django_spec_agents.utils import (
    chain_pairs,
)


class DefaultConversationStore(ModelConversationStore):
    """A ready-to-use model-backed store over ``StoredConversation``.

    Cross-device, per-user history with a cheap thread list. Add
    ``"django_spec_agents.contrib.store"`` to ``INSTALLED_APPS``, run
    ``migrate``, and pass an instance to your transport's
    ``conversation_store=``. For a bespoke schema, subclass
    [`ModelConversationStore`][django_spec_agents.ModelConversationStore] instead.

    Every query filters by the ``owner_id`` the base resolves, and by ``scope``. Two
    mounts over one table each pass their own, the mount's agent id, so each lists,
    opens, renames and deletes only its own threads, and a child thread's
    [`ThreadRef`][django_spec_agents.ThreadRef] carries it. ``None``, the default, is
    the unscoped partition every thread saved before ``scope`` existed belongs to, so
    giving an existing mount a scope hides its earlier threads from it. A title is derived
    from the first user message, at the first save that has one, and then left alone
    except by a rename; the preview re-derives on every save. Until then the title is the
    placeholder ``New conversation``, so a thread renamed to exactly that is titled from
    its first message again at its next save.

    Each message is a ``StoredMessage`` row. A save is still handed the whole transcript,
    and writes only from the first message that differs from the stored one, so appending
    to a long thread costs the messages appended. Two saves of one thread run one after
    the other, and the last one's transcript stands whole.

    Saving also reconciles which attachments the thread refers to, and deleting
    it drops the ones nothing else refers to, so an attachment's lifetime is tied
    to the conversations quoting it. An upload that was never sent belongs to no
    conversation, and the ``agent_store_prune_attachments`` command collects
    those instead.

    It is an
    [`UnlinkableConversationStore`][django_spec_agents.UnlinkableConversationStore]:
    ``unlink_parent`` writes NULL to the thread's parent columns and its lineage,
    and leaves its place in the list alone, as a rename does. A thread that acts through a
    chain keeps its lineage, or its next run would act as the person alone.

    It is a [`ConditionalConversationStore`][django_spec_agents.ConditionalConversationStore]
    too: ``save_existing`` takes the thread's lock, compares, and then saves as ``save`` does.

    Override ``conversation_deleted`` and ``conversation_unlinked`` to change rows of your
    own in the same transaction. A deleted thread's attachments go when the outermost
    transaction commits, so a delete that is rolled back keeps them.

    Deleting the owner's last thread with an id, in any scope, also deletes what the runs of
    that id stored: their steps, their logs, the wait of a parked one, and the messages queued
    for the thread. None can be resumed afterwards. A run that is live goes on and keeps its
    own rows, and approval claims stay.

    It is a [`SearchableConversationStore`][django_spec_agents.SearchableConversationStore]
    too: ``list_by_ids`` and ``list_by_title`` are one query each, however many threads the
    owner has. A title is matched ignoring case as the database folds it, which on SQLite
    is for ASCII letters alone.

    ``agent_model``, your ``AbstractNamedAgent`` model, opens a named agent's thread to more
    than its owner. ``load``, and nothing else, then also answers every person in the thread's
    chain and its agent's steward, while the policy's ``steward_valid`` holds and the agent's
    ``agent_id`` is this store's ``scope``. Every list, ``exists``
    and every write stay the owner's, so a reader finds the thread by its id. A bot whose user
    row is in the chain under the kind ``"user"`` counts as a person here. ``None``, the default,
    opens each thread to its owner alone.
    """

    def __init__(
        self,
        *,
        scope: str | None = None,
        allow_anonymous: bool = False,
        agent_model: type[Model] | None = None,
    ) -> None:
        check_column_widths(StoredConversation, scope=scope)
        super().__init__(allow_anonymous=allow_anonymous)
        self._scope = scope
        self._agent_model: Any = agent_model

    def check_identifiers(self, *, thread_id: str) -> None:
        """Raise ``IdentifierTooLongError`` for a ``thread_id`` its column cannot hold.

        It reads the column width and writes nothing, so a transport can refuse the
        id before it starts a run; ``preflight_identifiers`` calls it.
        """
        check_column_widths(StoredConversation, thread_id=thread_id)

    def _load(self, thread_id: str, request: HttpRequest) -> Conversation | None:
        found = super()._load(thread_id, request)
        reader = getattr(request, "user", None)
        if found is not None or self._agent_model is None or owner_id_for(request) is None:
            return found
        rows = StoredConversation.objects.filter(
            scope=self._scope, thread_id=thread_id, lineage__isnull=False
        )
        return next(
            (_conversation(row) for row in rows if self._may_read(row.lineage, reader)), None
        )

    def _may_read(self, lineage: Any, reader: Any) -> bool:
        """A person in the chain, or the steward of its agent, which must still run this scope."""
        chain = chain_pairs(ChildLineageRecord.from_json(lineage).chain)
        if (USER_PRINCIPAL_KIND, str(reader.pk)) in chain:
            return True
        if not chain or chain[0][0] != AGENT_PRINCIPAL_KIND:
            return False
        agent = self._agent_model._default_manager.filter(handle=chain[0][1]).first()
        return (
            agent is not None
            and agent.agent_id == self._scope
            and agent.steward == reader
            and ask_steward_valid(self._agent_model.agent_policy(), agent)
        )

    def _fetch(self, thread_id: str, owner_id: str | None) -> Conversation | None:
        row = self._thread_rows(thread_id, owner_id).first()
        return None if row is None else _conversation(row)

    def _store(self, conversation: Conversation, owner_id: str | None) -> None:
        parent = conversation.parent
        check_column_widths(
            StoredConversation,
            owner_id=owner_id,
            thread_id=conversation.thread_id,
            parent_thread_id=None if parent is None else parent.thread_id,
            parent_scope=None if parent is None else parent.scope,
            routine_id=conversation.routine_id,
        )
        messages = conversation.messages
        defaults: dict[str, object] = {"preview": derive_preview(messages)}
        if parent is not None:
            defaults.update(parent_thread_id=parent.thread_id, parent_scope=parent.scope)
        if conversation.lineage is not None:
            defaults["lineage"] = conversation.lineage.to_json()
        if conversation.routine_id is not None:
            defaults["routine_id"] = conversation.routine_id
        title = derive_title(messages)
        rows = self._thread_rows(conversation.thread_id, owner_id)
        with transaction.atomic(using=router.db_for_write(StoredConversation)):
            # A write comes first: it takes the row's lock, and SQLite waits only for a first one.
            written = rows.update(**defaults, updated_at=timezone.now())
            row, created = StoredConversation.objects.get_or_create(
                owner_id=owner_id or "",
                scope=self._scope,
                thread_id=conversation.thread_id,
                defaults={**defaults, "title": title},
            )
            if not (written or created):
                rows.update(**defaults, updated_at=timezone.now())
            if _gains_title(row, title):
                rows.filter(title=DEFAULT_TITLE).update(title=title)
            _write_messages(row, messages)
            reconcile_conversation_attachments(row, messages)

    def _store_existing(
        self, conversation: Conversation, owner_id: str | None, unchanged_since: Conversation | None
    ) -> bool:
        database = router.db_for_write(StoredConversation)
        rows = self._thread_rows(conversation.thread_id, owner_id).using(database)
        with transaction.atomic(using=database):
            # A write comes first, as in a save. One that is refused leaves the time as it was.
            if not rows.update(updated_at=F("updated_at")):
                return False
            if unchanged_since is not None and not _holds(rows.get(), unchanged_since.messages):
                return False
            self._store(conversation, owner_id)
            return True

    def _remove(self, thread_id: str, owner_id: str | None) -> None:
        database = router.db_for_write(StoredConversation)
        rows = self._thread_rows(thread_id, owner_id)
        with transaction.atomic(using=database):
            # Waits for a save in progress, whose new message rows the delete would not see.
            if not rows.update(updated_at=F("updated_at")):
                return
            referenced = list(
                StoredAttachment.objects.using(database)
                .filter(conversations__in=rows)
                .distinct()
                .values_list("pk", flat=True)
            )
            rows.delete()
            self.conversation_deleted(thread_id, owner_id)
            for name in self._client_thread_ids(thread_id):
                delete_thread_records(name, owner_id or "")
            transaction.on_commit(partial(delete_unreferenced, referenced), using=database)

    def _client_thread_ids(self, key: str) -> list[str]:
        """What a client may call the thread. In a scope, ``id`` of ``a:id`` may be another's."""
        return [key] if self._scope is not None else sorted({key, unkey_thread(key).thread_id})

    def conversation_deleted(self, thread_id: str, owner_id: str | None) -> None:
        """Override to change your own rows with a deleted thread; does nothing by default.

        Called once for each thread this store deletes, in the transaction of the delete and
        after the thread's row is gone, and never for a thread that does not exist. If it
        raises, the thread and its attachments stay. ``owner_id`` is the user's id as a
        string, or ``anon:<session key>``.
        """

    def _list(self, owner_id: str | None, limit: int | None) -> ConversationMetaList:
        rows = self._newest_rows(owner_id)
        return _metas(rows if limit is None else rows[:limit])

    def _list_by_ids(
        self, thread_ids: Collection[str], owner_id: str | None
    ) -> ConversationMetaList:
        return _metas(self._newest_rows(owner_id).filter(thread_id__in=thread_ids))

    def _list_by_title(
        self, text: str, owner_id: str | None, limit: int, thread_id_prefix: str
    ) -> ConversationMetaList:
        rows = self._newest_rows(owner_id).filter(title__icontains=text)
        if thread_id_prefix:
            # Not startswith: SQLite's ignores case, so a scope would match its other spellings.
            head = Left("thread_id", len(thread_id_prefix))
            rows = rows.alias(head=head).filter(head=thread_id_prefix)
        return _metas(rows[:limit])

    def _exists(self, thread_id: str, owner_id: str | None) -> bool:
        # Metadata-only, unlike the base's ``_fetch`` fallback: no message body is deserialized.
        return self._thread_rows(thread_id, owner_id).exists()

    def _rename(self, thread_id: str, title: str, owner_id: str | None) -> None:
        self._thread_rows(thread_id, owner_id).update(title=title)

    def _unlink_parent(self, thread_id: str, owner_id: str | None) -> None:
        database = router.db_for_write(StoredConversation)
        rows = self._thread_rows(thread_id, owner_id).using(database)
        with transaction.atomic(using=database):
            # A write comes first, as in a save: it takes the lock the read below relies on.
            rows.update(updated_at=F("updated_at"))
            held = rows.select_for_update().values("parent_thread_id", "parent_scope", "lineage")
            links = held.first() or {}
            if (links.get("lineage") or {}).get("chain"):
                del links["lineage"]
            cleared = [name for name, value in links.items() if value is not None]
            if not cleared:
                return
            rows.update(**dict.fromkeys(cleared))
            parent = _parent(links["parent_thread_id"], links["parent_scope"])
            self.conversation_unlinked(thread_id, owner_id, parent)

    def conversation_unlinked(
        self, thread_id: str, owner_id: str | None, parent: ThreadRef | None
    ) -> None:
        """Override to change your own rows with an unlinked thread; does nothing by default.

        Called once for each thread ``unlink_parent`` changes, in its transaction and after
        the link is cleared, and never for a missing thread or one with nothing to clear. If
        it raises, the link stays. ``parent`` is the thread it was linked to, which the row no
        longer names, or ``None`` when it had only a lineage.
        """

    def _newest_rows(self, owner_id: str | None) -> QuerySet[StoredConversation]:
        """This scope's rows, newest first; ordering by ``scope`` lets PostgreSQL use the index."""
        return StoredConversation.objects.filter(
            owner_id=owner_id or "", scope=self._scope
        ).order_by("scope", "-updated_at")

    def _thread_rows(self, thread_id: str, owner_id: str | None) -> QuerySet[StoredConversation]:
        """The owner's row for ``thread_id`` in this scope; anonymous is stored as ``""``."""
        return StoredConversation.objects.filter(
            owner_id=owner_id or "", scope=self._scope, thread_id=thread_id
        )


def _conversation(row: StoredConversation) -> Conversation:
    return Conversation(
        thread_id=row.thread_id,
        messages=list(_message_rows(row).order_by("position").values_list("body", flat=True)),
        owner_id=row.owner_id or None,
        parent=_parent(row.parent_thread_id, row.parent_scope),
        lineage=None if row.lineage is None else ChildLineageRecord.from_json(row.lineage),
        routine_id=row.routine_id,
    )


def _metas(rows: QuerySet[StoredConversation]) -> ConversationMetaList:
    """The metadata alone, in one query that reads no message."""
    return [
        ConversationMeta(
            thread_id=row["thread_id"],
            title=row["title"],
            updated_at=row["updated_at"],
            preview=row["preview"],
            owner_id=row["owner_id"] or None,
            parent=_parent(row["parent_thread_id"], row["parent_scope"]),
            routine_id=row["routine_id"],
        )
        for row in rows.values(
            "thread_id",
            "title",
            "preview",
            "updated_at",
            "owner_id",
            "parent_thread_id",
            "parent_scope",
            "routine_id",
        )
    ]


def _gains_title(row: StoredConversation, title: str) -> bool:
    """Both halves: test_only_the_save_that_brings_a_title_runs_a_query_for_it."""
    return row.title == DEFAULT_TITLE and title != DEFAULT_TITLE


def _message_rows(conversation: StoredConversation) -> QuerySet[StoredMessage]:
    """Its messages where it was read or written: a replica behind would mislead a save."""
    return StoredMessage.objects.using(conversation._state.db).filter(conversation=conversation)


def _holds(conversation: StoredConversation, messages: list[Any]) -> bool:
    """Whether it holds these. JSON may load a saved message in a spelling of another digest."""
    rows = _message_rows(conversation)
    stored = dict(rows.values_list("position", "digest"))
    digests = dict(enumerate(map(message_digest, messages)))
    if stored.keys() != digests.keys():
        return False
    differing = [position for position, digest in digests.items() if stored[position] != digest]
    bodies = rows.filter(position__in=differing).values_list("position", "body")
    return all(message_digest(body) == digests[position] for position, body in bodies)


def _write_messages(conversation: StoredConversation, messages: list[Any]) -> None:
    """Replace the stored messages from the first one that differs, reading digests alone."""
    rows = _message_rows(conversation)
    stored = dict(rows.values_list("position", "digest"))
    digests = [message_digest(message) for message in messages]
    start = next((i for i, d in enumerate(digests) if stored.get(i) != d), len(digests))
    if any(position >= start for position in stored):
        rows.filter(position__gte=start).only("pk").delete()
    rows.bulk_create(
        StoredMessage(conversation=conversation, position=i, body=messages[i], digest=digests[i])
        for i in range(start, len(messages))
    )


def _parent(thread_id: str | None, scope: str | None) -> ThreadRef | None:
    return None if thread_id is None else ThreadRef(thread_id=thread_id, scope=scope)


__all__ = ["DefaultConversationStore"]
