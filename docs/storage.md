# Storage

Storage here is **contracts plus reference implementations**. The protocols are
core because every transport needs the same persistence semantics; the HTTP
*views* over them are not — a browser thread drawer and an agent-to-agent peer
model the same history completely differently.

## The contracts

Three `Protocol`s, all `runtime_checkable`, all fully async so an implementation
can use the async ORM or a network backend:

- **`ConversationStore`** — `load` / `save` / `delete` a conversation, plus
  listing metadata for a history drawer.
- **`AttachmentStore`** — `save` / `open` / `delete` files a user attached.
- **`RunStore`** — a thread's run status and each run's event log, for runs
  that outlive their request ([below](#run-status-and-event-logs)).

You pass an instance to your transport; nothing is resolved from a dotted path.

## Owner scoping is the security boundary

Both contracts are **owner-scoped**, and this is the part to get right in a
custom implementation: a store filters by the acting user so one user can never
read or delete another's data.

`AttachmentStore.open` returns `None` for a missing **or cross-owner** id rather
than raising, so a caller maps both to a 404 — a cross-owner id must not be
distinguishable from a missing one.

`AttachmentStore.save` deliberately validates nothing about size or type. That
is the calling view's job, from its own config; the store just persists bytes
and returns a durable `AttachmentRef`.

## The `read_attachment` tool

The bytes never travel on the wire. A transport that has an attachment store
composes `build_attachment_toolset(store, request)` into the agent, and the
model reaches a file server-side, by id, only when it asks — through the same
owner-scoped `open` a download view would use.

Reading one has three outcomes:

| The attachment | What the model gets |
| --- | --- |
| Textual (`text/*`, JSON, XML, JavaScript, YAML, SVG) and valid UTF-8 | Its text, inline. |
| A type providers can read — PDF, PNG, JPEG, GIF, WebP — within the size cap | The bytes, as attached file content it can look at directly. |
| Anything else: an unreadable type, an oversized file, undecodable "text" | A one-line note with the name, type and size. |

Attached file content lasts for the run that read it. A run that continues after
an approval or an answer is a later run, as is the one for the user's next
message, and whether it has the bytes depends on how the caller stores history.
The note beside them therefore says they were attached when the tool ran, and
tells a model that cannot see them to call `read_attachment` again with the same
id before using them.

When the note reaches the model without the file, the model reads something plainer in its
place: "[report.pdf] is no longer attached. Call read_attachment again with the same id
('a1') before using its contents." The capability behind this, `DetachedFileNotes`, looks at
each model request for the file that belongs to each note:

- It changes only what the model is sent. The stored conversation, the event log and the step
  store's snapshot keep the note.
- A run resumed from a snapshot has the file, so its note stays as it is.
- It recognises the notes stored before 0.59.0, which said the contents were attached "for this
  turn".
- It matches a file by an id on the tool result's `metadata`. A client that posts its messages
  back drops the metadata, and the file is then matched by its type and size.

`build_agent` always composes it. Add it to an `Agent` you construct yourself, as an
`agent_factory` does:

```python
from django_spec_agents import DetachedFileNotes

agent = Agent(model, toolsets=[toolset], capabilities=[DetachedFileNotes()])
```

Tune the middle row with `AttachmentInlineConfig`:

```python
from django_spec_agents import AttachmentInlineConfig
from django_spec_agents.agent.attachment_toolset import build_attachment_toolset

toolset = build_attachment_toolset(
    store,
    request,
    inline=AttachmentInlineConfig(max_bytes=1024 * 1024),
)
```

**The type list is an allowlist rather than "everything that is not text", and
that is on purpose.** Bytes a provider cannot interpret are worse than useless:
a `.zip` or a `.exe` handed over as file content makes the provider reject the
whole request, so a broad rule would trade a model that cannot read your PDF
for a run that does not start.

**The size cap is much smaller than any upload cap you would set**, and for a
different reason: it bounds what one *request* carries. An inlined file rides in
a synthetic `user` message that the tool return serialises into, and that
message stays in the run's history, so every further model request in the same
run ships the file again. Base64 adds about a third — a 4 MiB PDF is roughly
5.5 MiB of provider payload each time, in tokens, in latency, and in the memory
the run holds it in.

It does not cost the conversation. The bytes never travel on the event stream,
so the client never receives them and the history it posts on the next turn
carries none; whether they outlive the run is the transport's decision, and the
AG-UI transport strips them on the way to storage. A *follow-up* question about
the same file is answered by reading the attachment again, server-side. That is
why the default sits at 4 MiB rather than at whatever your upload endpoint
accepts.

To never attach bytes:

```python
toolset = build_attachment_toolset(
    store,
    request,
    inline=AttachmentInlineConfig(media_types=frozenset()),
)
```

`AttachmentRef.mime` is client-declared, so the decision is made on a hint. The
failure mode of a mislabelled file is a provider rejecting the request, not a
disclosure — the store is owner-scoped either way.

Pass the same `AttachmentInlineConfig` to the spec tools (`attachment_inline=` on
`SpecToolset`, `SpecCapability` and `build_spec_capability`), so one config governs
a file a spec returns as well as an attachment the model asks for. The declared
`AttachmentRef.size` is trusted for the over-limit refusal: a file declaring more
than `max_bytes` is refused without being read, and one declaring less is still
read no further than `max_bytes + 1` bytes. The read runs thread-sensitive, on the
thread the rest of the request's synchronous work uses, and a cancelled call still
finishes it and closes the handle.

## Threads key by `(owner_id, scope, thread_id)`

Which has a consequence worth knowing before you mount two endpoints: **two
transports sharing one store share one user's thread list.** A conversation
started at `/internal/agent` shows up in `/public/agent`'s history and can be
resumed there — under the *public* agent's model, tools and guard policy.

On the reference models, give each mount's `DefaultConversationStore` its own
`scope`, the mount's agent id:

```python
from django_spec_agents.contrib.store.default_conversation_store import (
    DefaultConversationStore,
)

internal = DefaultConversationStore(scope="internal")
public = DefaultConversationStore(scope="public")
```

`StoredConversation` keys a thread by `(owner_id, scope, thread_id)`, so each store
lists, loads, renames, unlinks and deletes only its own threads, the same `thread_id`
in two scopes is two threads, and a list's `limit` counts this scope's rows alone.
The scope is a column, not part of the `thread_id`, so it is invisible on the wire
and costs the id none of its 255 characters; a child thread saved in a scope comes
back from `DefaultChildSessionIndex` as `ThreadRef(thread_id, scope)`, the scope
[child sessions](child-sessions.md) wake a thread under. A scope longer than the
column is refused at construction with `IdentifierTooLongError`.

`scope=None`, the default, is the unscoped partition: every thread saved before the
column existed (migration `0011_conversation_scope` leaves those rows NULL) and
every thread a store without a scope saves. **Giving an existing mount a scope hides
its earlier threads from it**, so set one on a mount that already has history only
with a data migration that writes the scope onto its rows. Unapplying `0011` drops
the column and fails with an `IntegrityError` once one owner holds the same
`thread_id` in two scopes, since the old key cannot tell them apart.

The key is two conditional unique constraints, one where `scope` is set and one
where it is NULL, as `StoredInboxClaim`'s is. Django creates a conditional
constraint only on a database with partial indexes, PostgreSQL and SQLite among
them.

The app's migrations run on PostgreSQL and SQLite. On MySQL the first one,
`0001_initial`, stops with a `TransactionManagementError`, so the app cannot be installed
there: write your own store over [`ModelConversationStore`][django_spec_agents.ModelConversationStore].

Over any other store, `ScopedConversationStore` partitions them without a migration:

```python
from django_spec_agents import ScopedConversationStore

internal = ScopedConversationStore(store, scope="internal")
public = ScopedConversationStore(store, scope="public")
```

**`:` is reserved in a scope name and one containing it is refused.** The
partition *is* the key prefix `scope:`, so a scope name that extends another —
`admin` and `admin:readonly` — makes the shorter scope's prefix match the
longer one's threads: it lists them, and load, rename and delete resolve there
too, silently and in both directions. Names that merely share a prefix
(`admin` / `administrators`) are fine; the separator ends the scope.

## Finding threads by id or by title

A host that resolves mentions needs the titles of a few threads, and a title search as the
person types. `list` answers either only by reading the metadata of every thread the person
has. The optional
[`SearchableConversationStore`](reference/persistence.md#searchableconversationstore)
protocol has a read for each:

```python
named = await store.list_by_ids(["t1", "t2"], request=request)
titles = {meta.thread_id: meta.title for meta in named}

matches = await store.list_by_title("budget", request=request, limit=10)
```

Both answer `ConversationMeta`, the newest first, for the acting user's own threads in the
store's scope.

- **`list_by_ids`** leaves out an id it does not know and one that is another owner's, without
  saying which, so an id a browser sent is safe to pass. Look a row up by its `thread_id`: the
  order is not that of the ids, and a repeated id is answered once. No ids answer an empty list.
  Each id is a parameter of one query, so cap how many a client may send.
- **`list_by_title`** matches the text anywhere in the title, as it is typed: `%`, `_` and spaces
  are plain characters. An empty text matches every title, so a picker that has just been opened
  shows the newest threads. `limit` is required, and one below 1 answers an empty list. Case is
  ignored as the database folds it; SQLite does that for ASCII letters alone, so there `école`
  does not find `ÉCOLE`.

`DefaultConversationStore` runs one query for each, however many threads the person has. A
subclass of it that narrows `_list` narrows `_list_by_ids` and `_list_by_title` as well.
`ModelConversationStore` offers both reads only to a subclass that defines both of those hooks,
and the session and null stores have neither. So check before calling, as for `unlink_parent`:

```python
if callable(getattr(store, "list_by_title", None)):
    matches = await store.list_by_title("budget", request=request, limit=10)
```

`ScopedConversationStore` offers them only over a store that has both. It passes the inner store
its scope as `thread_id_prefix`, which `list_by_title` applies before `limit`, so a busy sibling
scope cannot crowd rows out, as it can in the wrapper's `list(limit=)`. In a store of your own,
compare that prefix exactly: `startswith` ignores case on SQLite, and `Admin` and `admin` are two
scopes.

## Saving a thread only if nobody changed it

`save` writes whatever it is given: it makes a deleted thread anew, and it replaces what another
request saved a moment earlier. Code that loads a thread, adds to it and saves it can ask for more
with `save_existing`, on the optional
[`ConditionalConversationStore`](reference/persistence.md#conditionalconversationstore):

```python
import dataclasses

read = await store.load("t1", request=request)
changed = dataclasses.replace(read, messages=[*read.messages, note], parent=None, lineage=None)

written = await store.save_existing(changed, request=request, unchanged_since=read)
```

Leave `parent` and `lineage` out, as here: a save without them leaves the stored ones alone, while
the ones you loaded would undo an `unlink_parent` made since.

It answers whether it wrote, and `False` means that nothing was written:

- **Without `unchanged_since`**, the thread only has to exist. A run that ends after its thread was
  deleted does not bring the thread back.
- **With it**, the stored messages must also still be the ones that were loaded. Of two requests
  that loaded the same thread, one writes and the other is told, and can load the thread and try
  again.

Only the messages are compared, not a time: a rename or `unlink_parent` in between is no change, and
nor is a save of the same messages. Another owner's thread is answered as one that does not exist.

`DefaultConversationStore` compares under the lock that every save and delete of the thread takes, so
no other write comes between the check and the save. It reads digests, and a message's body only where
its digest differs. `ScopedConversationStore` offers the method only over a store that has it, and
`ModelConversationStore` only to a subclass that defines the hook
`_store_existing(conversation, owner_id, unchanged_since)`. A subclass of either that overrides
`save` alone, such as to redact text, does not have it, since it would pass your `save` by. To have
both, override `_store_existing` or `save_existing` beside `save`, or change what is written in
`_store`, which both use in `DefaultConversationStore`. The session and null stores do not have it
either, so check before calling:

```python
if callable(getattr(store, "save_existing", None)):
    written = await store.save_existing(changed, request=request, unchanged_since=read)
```

## Changing your own rows with a thread

A project often keeps rows of its own beside a thread, such as tags or a link to a ticket. Two
methods of `DefaultConversationStore` do nothing until a subclass overrides them, and run in the
same transaction as the store's own change:

```python
from django_spec_agents import ThreadRef
from django_spec_agents.contrib.store.default_conversation_store import (
    DefaultConversationStore,
)


class ProjectConversationStore(DefaultConversationStore):
    def conversation_deleted(self, thread_id: str, owner_id: str | None) -> None:
        ThreadTag.objects.filter(owner_id=owner_id, thread_id=thread_id).delete()

    def conversation_unlinked(
        self, thread_id: str, owner_id: str | None, parent: ThreadRef | None
    ) -> None:
        Subtask.objects.filter(owner_id=owner_id, thread_id=thread_id).update(detached=True)
```

| Method | Called once for each | `parent` |
| --- | --- | --- |
| `conversation_deleted` | thread that `delete` removed, after its row is gone | |
| `conversation_unlinked` | thread whose parent link or lineage `unlink_parent` cleared, after it is cleared | the `ThreadRef` the thread was linked to, or `None` if it had only a lineage |

- **Neither is called when nothing changed**: for a thread that does not exist, one that is
  another owner's or another scope's, or one with nothing to unlink.
- **An exception undoes the store's change** and reaches the caller of `delete` or
  `unlink_parent`. The thread is still there, with its attachments and their files.
- **`owner_id` is the string the store files the thread under**: the user's id, or
  `anon:<session key>` for an anonymous visitor.
- **`thread_id` is the store's own.** Under `ScopedConversationStore` it starts with the scope
  prefix. A store built with `scope=` does not pass the scope, and two scopes can hold the same
  `thread_id`, so give each mount's subclass what it needs to tell them apart.
- **Write them as plain methods, not `async def`.** The store calls them from synchronous code
  and does not await them. Work that cannot be rolled back, such as a request to another service,
  belongs in `transaction.on_commit`.

If your rows only have to go with the thread, you need no hook. Point a foreign key at it with
`on_delete=CASCADE`:

```python
class ThreadNote(models.Model):
    conversation = models.ForeignKey(
        "django_spec_agents_store.StoredConversation", on_delete=models.CASCADE
    )
```

That also covers a thread deleted without the store, such as through a queryset, where the hooks
are not called.

## What deleting a conversation removes

`DefaultConversationStore.delete` removes the conversation and what its runs stored, in one
transaction:

| Table | What a delete does |
| --- | --- |
| `StoredConversation`, `StoredMessage` | The row and its messages go. |
| `StoredAttachment` | Goes when no other conversation and no saved widget refers to it; see [Attachment lifecycle](#attachment-lifecycle). |
| `StoredRun`, `StoredSnapshot`, `StoredStepEvent`, `StoredToolEffect` | The rows of the thread's runs go. |
| `StoredSnapshotKey` | The [keys](#a-write-sent-twice-is-stored-once) of the thread's runs go. |
| `StoredRunLog`, `StoredRunEvent` | The logs of the thread's runs go. |
| `StoredInboundMessage` | The messages still queued for the thread go. |
| `StoredThreadRun` | The row stays, and the call it waited on is cleared. It then holds only ids, statuses and times. |
| `StoredApprovalClaim`, `StoredInboxClaim` | They stay. They hold no text, and an approval claim [stops a call running twice](#one-run-answers-an-approval). |
| `StoredMemory` | Stays: a memory is the person's, not a thread's; see [Erasure](#erasure). |

**What the runs stored goes with the last conversation that has the id.** A run's row names the
thread by the id its client sent, and no scope. So while the owner has another conversation with
that id, in a `scope=` or under a `ScopedConversationStore` prefix, every row below the first two
lines of the table stays, the text of the deleted conversation's runs included, and it goes when
the last of them is deleted. In a store with no `scope`, an id with a `:` may be a
`ScopedConversationStore` key, so the rows of the whole id and of the part after its first `:`
both go, each by this rule. A saved key also counts for the part after its first `:`, whatever its
scope, so a thread saved as `x:t1` keeps the rows of a thread `t1`. In a `scope=`, deleting `x:t1`
later does not remove them: the [clean-up loop](#cleaning-up-after-threads-already-deleted) does.

**Only a conversation saved in `StoredConversation` is counted.** A thread with that id that is not
saved there, because it is kept elsewhere or because its first run has not saved it yet, is not
counted, so its run rows, its run logs and its queued messages are deleted too, and the call it
waits on is cleared; a live run under a `DefaultRunStore` lease keeps its own rows and its log, but
not the messages queued for it. In a store with no
`scope`, this also holds for the part after the `:` of an id that has one (deleting `order:42`
clears an unsaved thread `42`).

**A `ScopedConversationStore` over a store with a `scope=`** files a thread `t1` under a key such
as `b:t1`. That store does not take the part after the `:` for the thread's id, since it could be
another mount's thread, so deleting the thread leaves what its runs stored. The
[clean-up loop](#cleaning-up-after-threads-already-deleted) removes it, for a thread with a run
row, a snapshot, a step event, a queued message, a run log or a waiting `StoredThreadRun` older
than the loop's age.

**A run that is live goes on**, and keeps its own rows and its log, which also hold the messages it
was given. A `DefaultRunStore` lease says which run is live. When your transport saves the thread
again as that run ends, deleting it again removes them. Otherwise they stay until you
[clean up](#cleaning-up-after-threads-already-deleted), and the log until it is pruned. Without a
`DefaultRunStore` no run is known to be live: all of the thread's rows go, and what the run stores
afterwards stays in the same way.

**No run of a deleted thread can be resumed or forked from.** Its `latest_snapshot` is `None`, as
for a run that never existed. A fork made before the delete has runs under its own thread, so it
can still be resumed, even if its first run was killed before its conversation was saved.

**A child session is a thread of its own** and stays with everything its runs stored, the task its
parent wrote for it included. Delete it as a thread to remove that.

**A run recorded under another id is not found.** A sub-agent that you give a step recorder of its
own files its rows under a conversation id of its own, unless you pass it the thread's. They stay
until you clean up.

Deleting `StoredConversation` rows without the store, such as through a queryset, removes none of
the runs' rows.

### Cleaning up after threads already deleted

Before 0.77 a delete left the rows of the runs behind. `delete_thread_records` removes them for one
thread, by the rules above, and does nothing while the owner has a conversation with that id. Run
this once in `manage.py shell` after you upgrade, and again whenever live runs may have left rows:

```python
from datetime import timedelta

from django.utils import timezone

from django_spec_agents.contrib.store.delete_thread_records import delete_thread_records
from django_spec_agents.contrib.store.models import (
    StoredInboundMessage,
    StoredRun,
    StoredRunLog,
    StoredSnapshot,
    StoredStepEvent,
    StoredThreadRun,
)
from django_spec_agents.contrib.store.utils import thread_waits

now = timezone.now()
before = now - timedelta(days=7)
runs = StoredRun.objects.filter(started_at__lt=before)
snapshots = StoredSnapshot.objects.filter(timestamp__lt=before)
events = StoredStepEvent.objects.filter(timestamp__lt=before)
queued = StoredInboundMessage.objects.filter(created_at__lt=before)
logs = StoredRunLog.objects.filter(updated_at__lt=before)
waits = StoredThreadRun.objects.filter(thread_waits(now), updated_at__lt=before)
threads = runs.values_list("owner_id", "conversation_id").union(
    snapshots.values_list("owner_id", "conversation_id"),
    events.values_list("owner_id", "conversation_id"),
    queued.values_list("owner_id", "thread_id"),
    logs.values_list("owner_id", "thread_id"),
    waits.values_list("owner_id", "thread_id"),
)
for owner_id, thread_id in list(threads):
    if thread_id is not None:
        delete_thread_records(thread_id, owner_id)
```

**Run it only if every thread is saved in `StoredConversation`.** It takes any other thread for a
deleted one. If one of your mounts records steps or runs here and keeps its conversations
elsewhere, or keeps none, leave its threads out of the loop, or its runs can no longer be resumed
and their logs are gone. The same goes for a fork whose first run was killed before its
conversation was saved. Set the age to longer than such a thread may wait.

## What ships

| Implementation | Use it when |
| --- | --- |
| `NullConversationStore` | The default. `load` returns `None`, `save`/`delete` no-op — the server stays stateless and the conversation lives in the client's posted history. A transport treats this as "persistence off". |
| `NullAttachmentStore` | The default. Uploads off. |
| `DjangoSessionConversationStore` | Per-user persistence with **no migration** — conversations live in the Django session, for as long as it does. **Not for a chat that streams its answers**, as django-ag-ui's does: Django saves the session before the first byte, so a thread saved while the response streams is lost. Use `DefaultConversationStore` there. |
| `ModelConversationStore` / `ModelAttachmentStore` | Abstract model-backed bases to subclass against your own models. |
| `ScopedConversationStore` | Wraps any of the above to partition by scope. `DefaultConversationStore(scope=...)` partitions at the query instead. |

## The reference models

The base package ships **no model of its own**, so projects that don't opt in
get no migration. To use the ready-made ones:

```python
INSTALLED_APPS = [
    ...,
    "django_spec_agents.contrib.store",
]
```

Then `migrate`, and pass the matching store to your transport
(`conversation_store=` / `attachment_store=` / `step_store=`). The app provides
`DefaultConversationStore`, `DefaultAttachmentStore`, `DefaultStepStore`,
`DefaultMemoryStore` and `DefaultRunStore`, and each is imported **from its own module**:

```python
from django_spec_agents.contrib.store.default_attachment_store import (
    DefaultAttachmentStore,
)
from django_spec_agents.contrib.store.default_conversation_store import (
    DefaultConversationStore,
)
from django_spec_agents.contrib.store.default_memory_store import (
    DefaultMemoryStore,
)
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.contrib.store.default_step_store import DefaultStepStore
```

The shorter `from django_spec_agents.contrib.store import DefaultConversationStore`
is the natural guess and it does not exist. It cannot: this is a Django *app*, so
`INSTALLED_APPS` imports the package itself, and a re-export there would import
models before the app registry is ready — `AppRegistryNotReady` at startup, for
every project, whether or not it uses the stores. The leaf path is the price of the
package being importable at all.

### One row per message

`StoredConversation` holds a thread's title, preview and links, and each message is a
`StoredMessage` row: its `position`, its `body` exactly as the transport gave it, and a
`digest` of that body. A save still hands the store the whole transcript. The store compares
digests and writes from the first message that differs, so a run that appends to a thread of
800 messages writes the messages it added and reads none of the others.

| A save that | Writes |
| --- | --- |
| appends a run | that run's messages |
| changes a message, or resubmits an earlier prompt | from that message on |
| only adds a parent or a routine | no message |

Two saves of one thread run one after the other, and the last one's transcript stands whole.

To read a transcript, call the store's `load`, or its rows in order:

```python
conversation.message_rows.order_by("position").values_list("body", flat=True)
```

Change a thread through `save`, not by editing a row: a `body` changed without its `digest`
looks unchanged to the next save, which then keeps your edit or writes over it depending on
what else moved.

#### The title and the preview

`DefaultConversationStore` derives both, and stores them so a thread list reads no message.

- **The title** comes from the first user message, cut to 60 characters, and is then kept. A
  message that is one command and nothing else is put in words: `/weekly-recap` gives
  `Weekly recap`. A thread saved before it has a message, as a child's or a routine's thread
  is, is called `New conversation` until a save brings one. A thread still called that from
  an earlier version is titled at its next save.
- **A rename** is kept through every later save, with one exception: a thread renamed to
  exactly `New conversation` looks like one without a title, so its next save titles it from
  its first message.
- **The preview** is the latest text the user or the assistant wrote, cut to 120 characters.
  A tool's result is never a preview.

`DjangoSessionConversationStore` follows the same rules when it lists, and keeps a rename to
`New conversation` too.

#### Upgrading to 0.46

Before 0.46 the transcript was one JSON column, `StoredConversation.messages`. Three
migrations replace it: `0012` creates the rows, `0013` copies every thread and `0014` drops
the column.

1. **Stop every process that runs the old version**, workers included. Old code cannot read a
   conversation once the column is gone, and what it saves during the copy can be lost, so
   this is not an upgrade to roll out one process at a time.
2. Back up the database, then run `migrate`. The copy commits one thread at a time, and it
   needs room for a second copy of the transcripts until `0014` runs.
3. Start the new version.

If the copy is interrupted, run `migrate` again: it starts over and replaces what it wrote.
A row whose column holds something other than a list stops it with the row's id, before
anything is dropped.

To go back, stop the new version and run `migrate django_spec_agents_store 0011`, which
rebuilds the column from the rows, then install the old one. Going back only as far as `0013`
leaves an empty column.

Code of yours that read `StoredConversation.messages` fails with an `AttributeError`, or a
`FieldError` in a query, and takes one of the two reads above instead.

### How long an id may be

Each id the stores key on is a `CharField(max_length=255)`: `owner_id`, `thread_id`,
`scope`, `conversation_id`, `run_id`, `parent_run_id`, `tool_call_id` and `operation_id`,
on every model that holds them. They sit in unique constraints and indexes, so they
stay bounded. The default stores check each one against its column before they
write, and raise `IdentifierTooLongError`, a `ValueError` exported from
`django_spec_agents`, naming the field and its limit. Nothing is written. A read
with an over-long id finds nothing, so `load` returns `None` and the step and
memory reads come back empty, on every database.

Without the check, SQLite would store the value and PostgreSQL would refuse the
row with a `DataError` midway through a run, after the model call. A transport that
takes `threadId` or `runId` from the client can answer the error as a bad request.
In memory's namespace mode the owner is the path's first segment, so that segment
is held to the same limit.

#### Refusing an id before the run starts

The write-time check fires when the store writes, which a streaming transport
reaches after the model and its tools have run. To refuse earlier, call
`preflight_identifiers(store, **ids)`, exported from `django_spec_agents`, before
the run starts:

```python
from django_spec_agents import IdentifierTooLongError, preflight_identifiers

try:
    preflight_identifiers(conversation_store, thread_id=thread_id)
    preflight_identifiers(step_store, run_id=run_id, conversation_id=thread_id)
except IdentifierTooLongError as error:
    return HttpResponseBadRequest(str(error))
```

It calls the store's `check_identifiers` method when the store has one, and does
nothing otherwise. The method reads the column widths only: it resolves no owner,
runs no query and writes nothing, so it is safe on the event loop. It is on no
protocol, so a custom store without it still satisfies `ConversationStore` and
`MemoryStore`, and its ids are checked, if at all, when it writes. The keywords
each default store takes:

| Store | `check_identifiers` keywords |
| --- | --- |
| `DefaultConversationStore` | `thread_id` |
| `DefaultStepStore` | `run_id`, `conversation_id`, `parent_run_id`, `tool_call_id` |
| `DefaultMemoryStore` | `operation_id` |

A keyword the store does not take is a `TypeError`, so a misspelt id fails loudly
rather than passing the preflight. `DefaultAttachmentStore` has no method: the
only id it keys on that a caller supplies is the owner, which the preflight leaves
to the write. `ModelConversationStore`, `ModelAttachmentStore`,
`DjangoSessionConversationStore` and the null stores have none either, having no
columns of their own.

`ScopedConversationStore` offers `check_identifiers` only when the store it wraps
has it, and applies its `scope:` prefix to `thread_id` before forwarding, so the
prefix counts against the column. A `thread_id` it refuses, there or in `save`, is
reported as the client sent it, against the room the prefix leaves:
`thread_id is 247 characters, over its 246-character limit in this scope` under
`scope="internal"`.

The default stores' errors carry `field`, `length` and `limit` beside the message,
so a transport can build its own answer; each is `None` on an error raised without
them.

The descriptive columns no index reads are `TextField`s and take any length: an
attachment's `name` and `mime`, `agent_name`, `tool_name`, the `idempotency_key` of a
tool effect, a step event or a snapshot, a run's `registration_id` and a memory
operation's `fingerprint`. Migration `0002_text_columns` widens those that are older.

### The app label, and upgrading from django-pydantic-agent

The app's label is `django_spec_agents_store`, so its nine tables are
`django_spec_agents_store_<model>` and its content types, and the permissions
hanging off them, sit under that label.

The same app shipped in django-pydantic-agent as `django_pydantic_agent_store`.
A database that installed it upgrades with the `migrate` a deploy runs anyway:
swap the `INSTALLED_APPS` entry,

```python
INSTALLED_APPS = [
    ...,
    "django_spec_agents.contrib.store",  # was "django_pydantic_agent.contrib.store"
]
```

and run `migrate`. The app's first migration, `0001_initial`, sees the old tables
and renames them in place: the tables, their constraints and named indexes, and the content types, so
permissions, group grants and admin log entries come along by key. The old app's
rows in `django_migrations` are deleted, and nothing is copied, so the rows are
the ones you had.

- **The old install has to be at its last migration**, `0005`, which shipped in
  django-pydantic-agent 0.20. Short of it, `migrate` stops with
  `OldInstallBehindError` and renames nothing: run `migrate` under
  django-pydantic-agent first.
- **Rolling back is one command before the old pin goes back**:
  `migrate django_spec_agents_store zero` renames everything back and records the
  old app's migrations again.
- **Some objects Django named itself keep the old names on PostgreSQL**: the index
  on an attachment's file, the check on its size, the link table's foreign keys and
  each table's primary key and sequence. When a later migration drops or replaces
  one of them, Django asks the database for the column's constraints rather than
  computing the name, so the old names show only to a person reading the schema.
  The exception is the `_like` index PostgreSQL keeps beside the file column,
  which Django drops by a name it computes, so the upgrade renames it too. On
  SQLite a constraint changes only by remaking its table, so there every name
  comes out new.

**Unapplying does the same on a database that never ran django-pydantic-agent.**
The migration cannot tell how it was applied, so on a fresh install
`migrate django_spec_agents_store zero` does not drop the store's tables: it leaves
them under django-pydantic-agent's names, records that package's five migrations
in `django_migrations` and moves the content types to its label. To remove the
store from such a database, drop those tables and delete those rows yourself.

What the upgrade leaves alone is everything stored or configured outside the
schema: the [attachment storage alias](#putting-attachments-somewhere-other-than-the-default)
and the stored files' `django_pydantic_agent/attachments/` prefix, the session key
`DjangoSessionConversationStore` keeps conversations under, and the
`django_pydantic_agent.audit` and `django_pydantic_agent.failure` loggers. Each
keeps django-pydantic-agent's spelling, so a project's `STORAGES`, `LOGGING`, live
sessions and stored files need nothing.

`DefaultAttachmentStore` keeps bytes in Django `Storage` and metadata in a row,
so S3 and friends come free through `STORAGES` — you don't configure anything
here beyond your normal Django storage backend.

### Putting attachments somewhere other than the default

Agent uploads are user-supplied files, and a project often wants them in a
private bucket rather than wherever its other media goes. Name a backend under
the `django_pydantic_agent_attachments` alias and attachments use it; leave the
alias out and they use `default`:

```python
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    "django_pydantic_agent_attachments": {
        "BACKEND": "myproject.storages.PrivateMediaStorage",
    },
}
```

The alias is resolved once, when the model's field is constructed, so it has to
be in `STORAGES` before the app's models are imported — settings, in other
words, which is where it already is.

**Point it somewhere new and the old attachments do not come with it.** Rows keep
the path they were written with, and that path is asked of the *new* backend — so
every attachment written before the switch reads as unavailable until you move
the blobs across yourself. Re-uploading is not a shortcut: it writes fresh copies
rather than finding the originals. Move the files, or accept the loss knowingly.

**The bucket policy needs `s3:ListBucket`** if you point the alias at S3. Saving
an attachment asks the backend whether a matching blob is already there, and with
that permission S3 answers 404 for a key that is absent. Without it S3 answers
403 instead, which django-storages re-raises — turning an upload that would have
been deduplicated into a 500.

A misspelled `BACKEND` raises rather than falling back to `default`. Silently
writing user-supplied files to the public default over a one-character typo is
the outcome this alias exists to prevent.

Everything from here down is the **reference implementation's** behaviour, not
the contract. `ConversationStore` and `AttachmentStore` stay id-based, the wire
is unchanged, and a session-backed or S3-only store you plug in yourself owes
none of this.

## The same file, uploaded twice

`StoredAttachment` carries a `sha256` of the file's bytes, hashed in chunks at
upload so a large file is never held in memory whole just to fingerprint it.
When an upload matches one the same owner already has, the new row points at the
blob already in storage instead of writing a second copy.

**A row per upload, even on a hit.** The row holds the `name` the composer shows
on the chip, so the same bytes sent again as `contract-final.pdf` keep that name
rather than inheriting the first upload's. What is shared is the file
underneath; the bytes are removed only when the last row pointing at them goes.

**Deduplication never crosses owners, and that is not an oversight.** Sharing one
copy of a document held by a hundred tenants would be the better trade on
storage alone. It is not available: a cross-owner hit tells you another tenant
holds a file whose bytes you already have, which is how you confirm that a named
party is a customer, or where a leaked document came from. The lookup is scoped
to one owner, and the index on the column leads with `owner_id` so the
cross-tenant question is not even the cheap one to ask.

Rows written before the column existed have no hash, so they cannot be matched
until `agent_store_backfill_hashes` fills them in.

## Attachment lifecycle

An attachment is reachable as long as a conversation or a saved widget refers to
it. A conversation's reference is derived, not declared. Saving a conversation reconciles the
`StoredConversation.attachments` relation from the attachment ids its own
messages carry — the web component already puts them there, on the user message,
as an `attachments` array of the refs it uploaded. No wire change and no client
change: the ids are in the payload either way.

The parse is total. A malformed entry degrades to "no reference" rather than
raising inside a save, and an id is resolved only against its own owner's
attachments, so a guessed or copied id links nothing.

Two consequences:

- **Deleting a conversation deletes the attachments nothing else refers to**, and
  their bytes. One quoted by a second thread, or shown by a saved widget, survives untouched.
  They go when the transaction commits, so a delete inside a transaction of your own that is
  rolled back keeps the thread and its files.
- **An upload that was never sent belongs to no conversation**, so no cascade
  will ever reach it. `agent_store_prune_attachments` is what collects those.

### A saved widget keeps the files it shows

A saved widget outlives its conversation, so it is a reference too. The saver records the
files a widget shows, by the attachment ids it read them from, each time it saves the widget:

```python
widget = save_widget(policy, request, draft, widget)
DefaultAttachmentStore().keep_for_widget(widget, attachment_ids, request=request)
```

`keep_for_widget` replaces what the widget showed before: pass every file it shows, and an
empty list when it shows none. It replaces only the references to the caller's own files, so a
shared widget a colleague saved again keeps the files its first saver showed. Like a
conversation's, an id is resolved only against the caller's own attachments, so another
owner's id or an unknown one records nothing; it returns the ids it recorded. The widget is
the host's model, which the store never names: a reference is kept by the widget's
`app_label.model_name:pk`, of its concrete model, so a proxy names the same widget. Call it in the transaction that saved the
widget, so the two commit together.

`keep_for_widget` and `release_widget` are methods of `DefaultAttachmentStore`, not of the
`AttachmentStore` protocol. The protocol is `runtime_checkable`, so a new member would make
`isinstance` refuse every store a project wrote against it, and its methods are async and
scoped to one owner, while a widget's references span owners and live in this app's own table.
A store of your own keeps the files its widgets show as it sees fit.

A file is deleted when nothing refers to it any more:

- **Deleting a conversation** deletes the files no other conversation and no saved widget
  refers to. A file a widget shows is kept.
- **Deleting a widget** is two calls in one transaction: release its files, then delete it.

  ```python
  with transaction.atomic():
      DefaultAttachmentStore().release_widget(widget)
      widget.delete()
  ```

  `release_widget` drops every reference the widget holds and, once the transaction commits,
  deletes the files no conversation and no other widget refers to. A rolled-back delete keeps
  them. The store connects no signal, so a delete that skips `release_widget` (a queryset
  `delete()`, the admin, a cascade from a deleted user) leaves its references behind; the prune
  command releases them.
- **Saving a widget again** with fewer files deletes the ones it dropped, of the caller's own,
  that nothing else refers to, once that transaction commits.
- **`agent_store_prune_attachments`** never collects a file a widget shows. It first releases
  the references of widgets that no longer exist (the row gone, or its model), then deletes the
  files left unreferenced and older than `--older-than`.
- **`DefaultAttachmentStore.delete`** still deletes the one attachment it is asked for,
  whoever refers to it.

`StoredAttachment.thread_id` is untouched by all of this and stays. It is a loose
label a project may set; the relation, not the column, is what lifecycle runs on.

**Nothing is ever deleted on a timer the library set up.** Deletion happens on a
cascade you can point at, or on a command you schedule. There is no TTL sweep.

Deleting `StoredConversation` rows by another route — a queryset `delete()`, the
admin — skips the cascade and leaves the attachments unreferenced. They are not
stranded permanently; the prune command is exactly what collects them.

## Maintenance commands

The `contrib.store` app ships seven, all of them opt-in and none of them
scheduled for you:

| Command | What it does |
| --- | --- |
| `agent_store_backfill_hashes` | Hash attachments stored before the `sha256` column existed, so they can take part in deduplication. A missing blob is a reported skip, not a failure. |
| `agent_store_prune_attachments` | Delete unreferenced attachments older than `--older-than` (default `24h`). |
| `agent_store_strip_inline_bytes` | Rewrite stored conversations to drop inlined base64 file content. `--include-preserved` also strips the files the AG-UI adapter was asked to keep; see [Files the project asked to keep](#files-the-project-asked-to-keep). |
| `agent_store_purge_memory` | Erase every stored memory file for one owner. |
| `agent_store_prune_snapshots` | Delete the step snapshots no resume or fork can read any more; see [Only the newest snapshot is kept](#only-the-newest-snapshot-is-kept). |
| `agent_store_prune_run_logs` | Delete the event logs of runs that ended over `--older-than` ago (default `24h`), never a live run's or a waiting thread's; see [Run status and event logs](#run-status-and-event-logs). |
| `agent_store_prune_runs` | Delete what the runs of a thread stored once its last activity is over `--older-than` ago (required), and memory receipts of that age; see [Pruning the runs of old threads](#pruning-the-runs-of-old-threads). |

All seven take `--dry-run`.

**`--older-than` is why `agent_store_prune_attachments` is safe to run.** References alone
cannot tell an upload abandoned last month from one sitting in a composer right
now — both have zero. The threshold is the floor on how long an upload must
survive before it counts as abandoned, so set it to comfortably more than the
longest a message may sit unsent in your product:

```bash
python manage.py agent_store_prune_attachments --older-than 7d --dry-run
```

### Reclaiming space from threads that inlined files

A transport that hands the model an attachment inline serialises the file into
the message list as base64, and the message list is persisted: a 2.6 MB PDF costs
roughly 3.5 MB in one message, loaded with the rest every time the thread is opened.
Transports have stopped writing them and strip them on the way in, but a row
already written keeps its payload until something rewrites it:

```bash
python manage.py agent_store_strip_inline_bytes --dry-run
python manage.py agent_store_strip_inline_bytes
```

It edits each message's JSON structurally rather than round-tripping it through a message
type, because that round trip is exactly what would drop each message's `id` and
the non-standard `attachments` array — the array that renders the chips and that
the attachment relation is reconciled from. The bytes themselves are not lost:
the attachment is untouched in the attachment store, and the model reaches it the
way it always does, by id.

It also strips a file a tool queued with `ctx.enqueue`, which is stored one level down: in an
activity message of type `pydantic_ai_enqueued_messages`, whose `content` holds the delivered
messages under `messages`. The inline `image`, `audio`, `video` and `document` parts of those
messages go; their text and the files given by URL stay, and so does every other field and
every other activity type. A delivered message that was only a file stays with an empty
`content`, as a top-level message does, so the activity is never deleted and the thread still
loads and replays. After upgrading from a version that did not look there, run the command again
to reclaim what it left.

#### Files the project asked to keep

pydantic-ai's AG-UI adapter can keep the files a thread holds (`preserve_file_data`). It writes
each one as its own activity message, of type `pydantic_ai_file`, whose `url` is a base64
`data:` URL. By default the command leaves those alone, because the project asked to keep
them. It prints how many it left:

```text
Rewrote 0 conversation(s), reclaiming 0 byte(s).
Left 2 preserved file(s) in place, because the project asked to keep them; --include-preserved strips them.
```

The second line appears only when there are such files. To strip them as well, add the option.
Run it with `--dry-run` first, as above:

```bash
python manage.py agent_store_strip_inline_bytes --include-preserved --dry-run
python manage.py agent_store_strip_inline_bytes --include-preserved
```

The activity stays in its place, as a record. It keeps its `id` and its fields, except that its
type changes from `pydantic_ai_file` to `django_spec_agents_stripped_file` and its `url` key is
removed, so the bytes are gone. The adapter does not know the new type, so it loads nothing
of the file. The model no longer sees it, and the thread opens and replays without it. A
frontend that draws `pydantic_ai_file` stops drawing it. The row is never deleted. A file
given by an `http(s)` URL holds no bytes and is never touched, and a second run finds
nothing. The option reaches a preserved file inside a `ctx.enqueue` activity too.

Stripped bytes cannot come back from the thread. Keep a backup if you may need the files.

A host built on `django-ag-ui` gets the switch that creates these files only in
`django-ag-ui` 0.112.0, which is not released yet. Until then a project that builds its own
adapter with `preserve_file_data` is the only one with such rows.

## Step persistence

`DefaultStepStore` is the durable, owner-scoped equivalent of
`pydantic-ai-harness`'s own `SqliteStepStore` / `FileStepStore`. Note the
direction of the contract: it **structurally satisfies harness's `StepStore`
protocol** — that protocol is upstream's, not this package's, and this package
does not redeclare it. Owner scoping is entirely ours; no harness record carries
one, which is what makes the store multi-tenant rather than a single-user
ledger.

It needs the `[harness]` extra, since the protocol it satisfies lives there.

Resuming a run reads its latest snapshot with `latest_snapshot(run_id=...)`. That
is the newest snapshot by insertion order, not the highest `step_index`, and only
`complete` ones unless you pass `include_interrupted=True`. A `complete` snapshot
is a safe point to resume from. An `interrupted` one is a rescue point saved
mid tool cycle, for example after a crash, so its pending tool calls may need to
be re-run or closed out. Check `list_unresolved_tool_effects` for the run before
resuming from one. Its `messages` are already a `list[ModelMessage]`, ready for
`Agent.run(message_history=...)`.

### Only the newest snapshot is kept

`pydantic-ai-harness` saves the whole message history after every tool step. The store keeps
what a resume or a fork can read and deletes the rest as it saves: a `complete` snapshot
leaves the run one row, and an `interrupted` one replaces the run's earlier interrupted rows
and keeps its newest `complete` one. `latest_snapshot` answers as it did before. This saves
disk, not write volume, because each save is still written in full.

The table is therefore a resume point and not a history. Rows an earlier release stored stay
until their run saves again, or until you run the command, which goes by the same rule:

```bash
python manage.py agent_store_prune_snapshots --dry-run
python manage.py agent_store_prune_snapshots
```

### Pruning the runs of old threads

A run's rows are kept until its thread is deleted, and its last snapshot holds the whole message
history. To delete those of threads nobody uses any more, schedule the command with an age of your
own. It has no default, because of [what is lost](#what-a-pruned-thread-can-no-longer-do):

```bash
python manage.py agent_store_prune_runs --older-than 90d --dry-run
python manage.py agent_store_prune_runs --older-than 90d
```

It deletes the `StoredRun`, `StoredSnapshot`, `StoredSnapshotKey`, `StoredStepEvent` and
`StoredToolEffect` rows, and prints how many. `--dry-run` prints the same counts and deletes nothing.

**A thread's runs go together or not at all**, since a later run reads the earlier ones. The age is
that of the thread's last activity: the newest of its runs, snapshots, events, tool effects, run logs
and queued messages, the last change of its run status, and the last save of a conversation with its
id, in any scope. Each owner's threads are judged apart.

**What is kept, however old:**

- every run of a thread that waits for an approval or an answer, by the rule the
  [run logs](#run-status-and-event-logs) go by, and of a thread with a live run. Both are read from
  `DefaultRunStore`. Without it no thread is known to wait, so choose an age longer than a person may
  take to answer.
- every run of a thread where a call's [approval claim](#one-run-answers-an-approval) is live, and
  every approval claim, live or not: a settled one stops the call running twice.
- the conversation with its messages, its run status and its run logs, which have
  [a command of their own](#run-status-and-event-logs).
- what a [work item](work-items.md#hold-the-work-to-its-budget) has spent, so its budget does not
  start again.

**A run whose conversation was deleted or never saved** is pruned too, by the age of the runs that
name the same thread. One that names no thread goes by its own age.

A run that starts while the command works loses nothing it writes: each thread is locked and checked
again before its rows go, in one transaction for each thread, and a row newer than the age is never
deleted.

**Memory receipts** (`StoredMemoryOperation`) older than the age go as well, whatever their thread. A
receipt lets a memory write that is sent again answer without a second effect, so choose an age longer
than any retry of yours. The memories stay.

#### What a pruned thread can no longer do

The thread still opens, and a new message starts a new run in it. But for its pruned runs:

- **No run can be resumed**, as `latest_snapshot` is `None`. A settled wait ends with the runs, so
  `claim(..., resumes=run_id)` raises `RunNotParkedError`. An approval that is still on a screen but
  no longer waited for cannot be answered.
- **No run can be forked from.** A fork made earlier has runs of its own and still works.
- **A surface drawn earlier cannot be saved as a widget** by a transport that finds it in the thread's
  events and snapshots, as django-ag-ui does. This includes one that a fork took over from the pruned
  thread. A widget already saved stays.

### A write sent twice is stored once

`pydantic-ai-harness` sends a key with each step event, snapshot and run registration, and a retry,
such as one of a durable engine that lost the answer to the first try, sends the same key. The
store keeps the first write and drops the repeat without an error, also when the two arrive at the
same moment:

| Write | Its key | A repeat |
| --- | --- | --- |
| `append_event` | `idempotency_key` | Adds no event. |
| `save_snapshot` | `idempotency_key` | Changes nothing, even when a newer snapshot has replaced the first one. |
| `register_run` | `registration_id` | Leaves the run as first registered. |

A key counts for one run of one owner, and as written, case included. A run that is stored under
another `registration_id`, or under none, is not registered again: `register_run` raises a
`ValueError`, as harness's own PostgreSQL store does.

**A write with no key is stored each time**: two events are two rows, a snapshot supersedes the ones
before it, and a run is overwritten but keeps the `registration_id` it has.

**A record you read back carries its key.** To change a snapshot you read and save it again, give the
copy `idempotency_key=None`, or it is dropped as a repeat of the first:
`dataclasses.replace(snapshot, messages=..., idempotency_key=None)`. The same goes for an event.

The key of an event or a registration is on its row. A snapshot's is also kept as a
`StoredSnapshotKey` row, a digest of the key, because the snapshot itself is deleted as soon as a
newer one replaces it. Deleting the thread deletes the keys with
[the rest of what its runs stored](#what-deleting-a-conversation-removes), and
[pruning its runs](#pruning-the-runs-of-old-threads) deletes them too, so a write that is retried
after that is stored as new.

Keys are kept from migration `0018_step_retry_keys` on. What an earlier release stored has none, so
a retry of a write from before the upgrade is not recognised.

### One run answers an approval

Two requests that approve the same waiting call at the same moment would each run it.
`DefaultStepStore` is an `ApprovalClaiming` store, so a transport can give the approval to one
of them. An approval is named by the run that asked and the call:

```python
from datetime import timedelta

approval = {"run_id": asking_run_id, "tool_call_id": tool_call_id, "claimed_by": run_id}

if not await step_store.claim_approval(**approval, lease=timedelta(minutes=10)):
    ...  # another run has it, or it was answered: refuse this request
```

| Method | When the run calls it | What follows |
| --- | --- | --- |
| `claim_approval` | before it answers the call | no other run gets the approval while the lease lasts |
| `settle_approval` | just before the call runs, or when it is denied | no run can claim it again |
| `release_approval` | when it ends before the call starts | any run can claim it again, unless it is settled |
| `reopen_approval` | when it settled an approved call, or was stopped while settling it, and the call never started | any run can claim it again, settled or not |

- **Make the lease at least the run's timeout.** A worker that is killed releases nothing, and
  the person can approve again only once the lease has passed. The run that holds the claim can
  call `claim_approval` again to renew it.
- **Do not run the call when `settle_approval` answers `False`.** The lease passed and another run
  took the approval, so that run answers the call.
- **Reopen only an approved call that you know never started.** A run stopped while `settle_approval` is
  being written leaves a call that never ran under an approval no one can give again.
  `reopen_approval` gives it back. Called after the call has started, it lets the call run a second
  time. In a `finally` that cannot tell, call `release_approval`: it answers `False` on a settled
  approval.
- **Never reopen a denial.** A denied call never starts either, and the store cannot tell the two
  apart, so reopening one lets the denied call be approved.
- **You need not wait for that write before you reopen.** A cancelled `settle_approval` can still be
  writing. If it lands after `reopen_approval`, it changes nothing, whether the approval is free or
  another run has claimed it. A run that reopened must not claim again under the same `claimed_by`,
  because the late write would settle that claim.
- **Reopen again if it raises.** `reopen_approval` can itself wait for the settling write, and the
  database can refuse it, as SQLite does when its lock timeout passes. The approval may then still
  be settled.
- **Give each request its own run id.** `claimed_by` is how the store tells two runs apart, so
  two requests with the same id both get `True`. `RunStore.claim` refuses an id that was used.
- **Settle a denial too.** A denied call leaves no tool effect, so an unsettled denial could
  be approved when its claim lapses.
- **A call that asks again is another approval**, because the run that asks is another one.
- **An anonymous request the store records nothing for is answered `True` by every method.** Its
  approval still runs, and two sent at the same moment both run the call. With
  `allow_anonymous=True` the claim is kept under the session, as the rest of the store is.

The claim is a `StoredApprovalClaim` row, one per owner, run that asked and call:

| Column | What it holds |
| --- | --- |
| `owner_id`, `run_id` | whose approval it is, and the run that asked for it |
| `tool_call_digest` | the SHA-256 of the call's id, in hex |
| `claimed_by`, `claimed_at` | the run that holds it, and since when |
| `lease_expires_at` | when another run may take it, unless it is settled |
| `settled_at` | when it was answered, empty until then |

Deleting `StoredToolEffect` rows frees no approval. Keep a claim when you delete its thread: it holds
no text of the conversation, and without it a call that is still running could be approved again.

A step store of your own may leave these methods out. A transport checks
`callable(getattr(store, "claim_approval", None))` first, and checks `reopen_approval` the same way
on its own, because a store may have only the other three. A store that wraps another one has to
forward all four.

#### Upgrading to 0.77

Before 0.77 a claim was a `StoredToolEffect` row whose `status` was `approval_claimed` or
`approval_settled`. Migration `0016_approval_claims` moves those rows, and adds a check constraint
that refuses a new one, so no call runs twice while two releases serve side by side. Run `migrate`
first, then replace the old processes. Until the last one is gone:

- **An approval sent to an old process fails.** The database refuses its claim with an
  `IntegrityError`, whether the approval is free or a new process holds it. The call does not run and
  nothing is recorded, so the person can approve again, and a new process takes it.
- **A claim an old process held when it moved is no longer that process's.** Its `settle_approval`
  answers `False`, so an approved call that had not started does not run, and it cannot release the
  claim: the approval, or a denial it had not settled, can be answered again once the lease has
  passed.
- **An old process cannot reopen what it settled before the move.** If that call never started,
  delete its `StoredApprovalClaim` row to let the person approve again.

Everything else an old process does is unchanged, its tool effects included. A new process started
before `migrate` finds no table, so its approvals fail too. On PostgreSQL the migration locks the
tool effects table while it moves the claims and checks the other rows.

`migrate django_spec_agents_store 0015` moves the claims back. Run it before you start an old
release again, or every approval sent to that release fails.

#### Upgrading to 0.78

Run `migrate`, then replace the workers, and only then the processes that queue work. Stop every old
worker before the first new one starts, since a worker queues starts too, for a child session or a
wake. A start queued by 0.78 for a thread that has a lineage, such as a child session's or a wake of
one, names a field that an older worker does not know. `run_headless` there refuses it, and the run
never starts, also when no work item has a budget.

On PostgreSQL `0018_step_retry_keys` locks the run, snapshot and step event tables for reads and
writes until it commits, and `0019_index_steps_by_conversation` lets the last two be read but not
written while it builds their indexes. A run that saves a step waits meanwhile.

### `list_runs` answers oldest first

Ascending `started_at` is upstream's documented protocol order — `StepStore`
invites callers to take the most recent run with `[-1]` — so the store keeps it
rather than serving the order a list happens to want to display. A UI showing
recent runs first sorts where it renders; a store that reversed the contract
would hand that idiom the oldest run instead, silently, and only where more than
one run exists.

### Only an owner's newest runs

`list_runs` has no limit, so it loads every run the owner ever had. For a page that shows a few,
`DefaultStepStore` has `list_newest_runs`, which is not part of harness's protocol:

```python
for listed in await step_store.list_newest_runs(limit=50):
    listed.record  # the RunRecord
    listed.snapshot  # what latest_snapshot(run_id=...) answers, None where nothing can resume
```

It answers **newest first**, the opposite of `list_runs`. It takes two queries and returns at most
two rows for each run, however many the owner has, and without a prefix what it reads does not grow
with them either. The snapshot comes with its messages, so a list can show what a run was asked
without another query. `limit` is a count, so `0` answers no run: to list them all, call
`list_runs`.

Where several mounts share a store under a run-id prefix, pass it as `run_id_prefix="internal:"`. It
is applied before the limit, so another mount's newer runs take none of the places. It is compared
as written: `%` and `_` stand for themselves, and case counts on every database. With a prefix that
few or no runs have, PostgreSQL searches all of the owner's runs to find them.

It cannot tell you when each conversation began: a thread's first run may be older than the
owner's newest ones. Use `list_runs(conversation_id=...)` for that.

A step store of your own may leave the method out. A transport checks
`callable(getattr(store, "list_newest_runs", None))` first and reads `list_runs` where it is
missing. A store that wraps another one forwards the method only if the inner one has it, and puts
its own prefix in front of the one it is given.

Full signatures in the [persistence reference](reference/persistence.md).

## Spend counters

`DefaultSpendStore` is the database equivalent of pydantic-ai-harness's
`PostgresSpendStore`, for PostgreSQL and for SQLite (see below), and the `store` a
[`SpendLimitsConfig`](policy.md#spend-limits) names. It satisfies harness's
`BatchSpendStore` protocol and needs the `[harness]` extra.

```python
from django_spec_agents.contrib.store.default_spend_store import DefaultSpendStore

spend_store = DefaultSpendStore()
```

Build it once and share it, unlike `DefaultStepStore`: it holds no request and scopes
nothing, since a budget's key already names its partition (a user, a run, a day). Each
window is a `StoredSpendCounter` row, keyed by the SHA-256 of its key so a long
conversation id fits the index, with dollars held as whole billionths. Every window of
one response is applied in one transaction, so all of them count or none does. A
response presented twice, as recovery outside a durable journal can, is counted once
while its `StoredSpendMarker` lives, `dedup_retain` (an hour) or the window's own
horizon, whichever is shorter; `dedup_retain=None` keeps no markers.

A window past its horizon reads as zero and restarts at its next write. Horizons are
measured on `clock`, the application's clock (`timezone.now` unless given), not the
database's, so keep the workers' clocks in step. Every `sweep_every` (256) entries a
store writes, it deletes the expired rows, skipping any another connection holds; a failed
sweep is logged and the write still counts. A key cannot contain a NUL character, which
PostgreSQL refuses in text, and `dedup_retain` must be positive or `None`.

SQLite refuses a second writer's lock upgrade at once, with `database is locked` and no
wait, so concurrent workers on it need `"transaction_mode": "IMMEDIATE"` in the database
`OPTIONS`, which Django 5.1 added; below 5.1 concurrent workers on SQLite can fail a write.
One ASGI process is unaffected.

```python
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": BASE_DIR / "db.sqlite3",
        "OPTIONS": {"transaction_mode": "IMMEDIATE", "timeout": 20},
    }
}
```

## Run status and event logs

A run started on the server with no stream, or one whose browser leaves, has
to be visible from anywhere: which thread is busy, which is waiting on an
answer, what the run has said so far. A `RunStore` holds that, apart from the
transcript, which stays in the `ConversationStore` with any partial output. It
is a separate protocol, so a `ConversationStore` written before it still
satisfies its own. A transport with no run store behaves as it always has: no
claim, no conflict, no detach.

`DefaultRunStore` is the reference implementation, one instance for every
request, keyed by the owner it resolves from each request:

```python
from datetime import timedelta

from django_spec_agents.contrib.store.default_run_store import DefaultRunStore

run_store = DefaultRunStore(log_retention=timedelta(hours=6))
```

**One run per thread.** `claim(thread_id, run_id, request=..., lease=...)`
takes the thread in one conditional update: it wins when no run holds the
thread or the holder's lease has lapsed, and a second claim loses with the
holder's id in the answer, for a transport's 409. The holder keeps its claim
with `renew` and gives it up with `finish`. A run that is no longer the live
holder cannot renew, append or finish, so an owner presumed dead never
overwrites the run that replaced it.

**Resuming a park, and giving a claim back.** `DefaultRunStore` is also a
`ResumableRunStore`, a sub-protocol of `RunStore` with two more pieces. A store
written against `RunStore` alone stays one, so a transport checks
`callable(getattr(store, "release", None))` before it uses either. It reads the
method itself, not `isinstance`, which a proxy that forwards with `__getattr__`
fails on Python 3.12 and later. That check sees the method name only, and every
`RunStore` has `claim`, so a store of your own that defines `release` must also
take `resumes=` on `claim`:

- `claim(..., resumes=parked_run_id)` wins only while the thread is `waiting`
  with that run as its `last_run_id`, and the condition is part of the claim's
  one conditional update. Of two resumes of the same park, a double click or two
  tabs, exactly one wins. Every refused resume raises `RunNotParkedError` and
  writes nothing, never a busy answer, so no client retries a resume that cannot
  succeed: the thread is running (the error's `active_run_id` names the holder,
  the winning resume or another run), idle (unless its wait was settled, below),
  failed, parked on another run, or running under a lapsed lease.
- `release(thread_id, run_id, request=...)` gives back a claim the run still
  holds: the thread's status, reason, waiting record and `last_run_id` return to
  what they were before the claim, its lease and cancel are cleared, and the
  released run's log is deleted, so its id may be claimed again. A claim that
  displaced a holder whose lease had lapsed restores the thread as `failed` with
  reason `interrupted`, as `get` read it before the claim. A transport that
  claims and then has its enqueue refused releases the claim, so a resumed park
  stays parked rather than reading `failed`. A thread that held no run before
  reads as unknown again. `release` answers `False` and changes nothing for a run
  that is not the live holder, and for a claim taken before the
  `0007_thread_run_prior` migration, which has no prior state to restore.

**Page tools that are answered without a run.** A detached run can park on calls of the page's own
tools, kind `external`. If the page then stores their results and starts no run, as when it has met
its limit of tool rounds, nobody has anything left to answer, but the thread still reads `waiting`.
`settle_waiting(thread_id, run_id, tool_call_ids, request=...)` on the optional `SettlingRunStore`, a
sub-protocol of `RunStore`, drops those calls from the wait. Here `run_store`, `run_id` and
`results` are your transport's own:

```python
settle = getattr(run_store, "settle_waiting", None)
if callable(settle):
    settled = await settle(
        thread_id, run_id, [result.tool_call_id for result in results], request=request
    )
```

| The thread | Answer | Afterwards |
| --- | --- | --- |
| waited only on those calls | `True` | `idle`, with no reason |
| also waits on another page call, an approval or a question | `True` | `waiting` on what is left |
| waits on none of them, or only an approval or a question is named | `False` | unchanged |
| is held by a run, or another run came last | `False` | unchanged |

- **Store the results first.** The run store does not keep them, and a thread it reports `idle` looks
  finished.
- **An approval or a question is never dropped**, even when its id is passed: a person answers it.
- **The run can still be resumed.** `last_run_id` stays, and `claim(..., resumes=run_id)` wins once, as
  for a parked run, until another run claims the thread. This is the one `idle` thread a resume is
  not refused for.
- **It claims nothing**, so an approval or a start at the same moment is not refused because of it. A
  claim that lands first wins, and `settle_waiting` answers `False`. Two callers that settle different
  calls of one thread both have theirs dropped.
- **It starts nothing.** Messages queued for the thread wait for its next run, or for a `wake_thread`
  of your own, as after `finish`.
- **An idle thread no longer keeps its logs** (below): each is pruned by its own age again.

A store of your own may leave the method out, so read it as above, not with `isinstance`, which a
proxy that forwards with `__getattr__` fails on Python 3.12 and later. A store that wraps another one
has to forward it. If yours has `release` too, its `claim` must take `resumes=` for a settled run.

**How a run ended** goes to `finish` as a `RunOutcome`:

| Outcome | Thread status | Reason |
| --- | --- | --- |
| `completed` | `idle` | |
| `waiting` | `waiting`, with a `RunWaiting` for each call it parked on | |
| `cancelled` | `idle` | |
| `timed_out` | `idle` | `timed_out` |
| `error` | `failed` | `error` |

A thread still `running` after its lease lapses, as after a restart, reads as
`failed` with reason `interrupted`. The run's id stays on the thread as
`last_run_id` after it ends: a parked run's id is what a resume answers to.

`waiting` is a tuple everywhere it is carried: on `ThreadRunState`, `finish`, `RunStop`
and `ChildSession`. It holds one `RunWaiting` for each deferred call the run parked on,
in the order the run deferred them, and is empty when the thread is not waiting. `finish`
and `RunStop` take a non-empty `waiting` exactly when the outcome is `waiting`, and raise
`ValueError` otherwise. The `0008_waiting_calls` migration rewrites a stored single call,
in `waiting` and `prior_waiting`, as a one-element list; unapplied, it keeps each list's
first call.

A transport builds one `RunWaiting` per deferred call with `build_run_waiting(requests,
tool_call_id, summary=..., destructive=...)`, which reads `kind` from the run's
`DeferredToolRequests`: `approval`, `question` for a tool that deferred with
`CallDeferred(kind="question")`, or `external`. These are upstream's `DeferredToolKind`
values, so a row stored before `kind` was typed loads unchanged.

For a call on a [connector](connectors.md)'s tool, the transport can also pass `connector=`, a
`WaitingConnector` that says which remote server gets the call. It is kept as
`RunWaiting.connector`, so an approval shown after a reload, or for a routine or a child session,
can name the server too:

| Field | What it says |
| --- | --- |
| `id`, `name`, `host` | The connector's key as a string, its name, and the host of its URL |
| `editable` | Whether the person may change the connector |
| `shared_credential` | Whether everyone's calls use one credential |
| `can_always_allow` | Whether the person may always allow this tool; `None` where the transport could not tell |

- It is as it was when the run stopped. A connector renamed since keeps its old name there, and a
  permission in it can be out of date, so check the permission again when the person acts on it.
- It is `None` for every other call, and for a call stored by 0.70.0 or older.
- `DefaultRunStore` stores the `connector` key only when there is one, and ignores a stored key it
  does not know, there and in the connector. Version 0.70.0 and older do not ignore it: `get` and
  `get_many` raise `TypeError` there for a thread parked with a connector. So run 0.71.0 in every
  process that reads the store before one of them passes `connector=`.

**Run ids are single-use per owner.** The resumed run, like a retried one,
claims the thread under a fresh id; `claim` refuses an id its owner has claimed
before with `RunIdReusedError`, writing nothing, so a transport can answer it as
a client error rather than a server one.

**The log is append-only and numbered.** `append(run_id, events, request=...)`
numbers a batch of opaque JSON events on from the run's last, starting at 1,
and `read(run_id, after=n)` pages from any number, so a reader that reconnects
asks for what it has not seen. Nothing edits an entry. An append is one
conditional update, which checks the run still holds a live lease and takes the
next numbers in the same statement, then the insert of the batch (`UPDATE ...
RETURNING` on PostgreSQL and SQLite 3.35 or later; elsewhere the update is
followed by a read of the new number).

**Pruning is the host's to schedule.** `prune()` deletes whole logs once their
run has been over for `log_retention` (a day by default), counting a run that
never finished from its last write, never touching one under a live lease, and
keeping every log of a waiting thread (below).
Nothing calls it for you, and it reads no setting: schedule the
`agent_store_prune_run_logs` command (cron, a Celery beat, a platform
scheduler), passing your store's window as `--older-than`:

```bash
python manage.py agent_store_prune_run_logs --older-than 6h
```

`--dry-run` counts what that would delete, and deletes nothing.

**A waiting thread keeps its logs.** While a thread is `waiting`, `prune()`
deletes none of its run logs, however old: not the parked run's, and not those of
the runs before it, since a transport may check a call held again after an
approval against a parent run's log. The same holds while a live run's claim has
replaced the wait, because `release` can put it back.

The logs are kept until a run on the thread ends with an outcome other than
`waiting`, such as the resume that carries an approval or a denial, or until
`settle_waiting` drops the last call the thread waits on. Each is then
pruned by its own age again, so one already past the window goes at the next
prune. A claim that replaced a wait and then lapsed leaves the thread `failed`,
which holds nothing back.

So **a thread nobody answers keeps its logs until it is deleted.** Nothing in this
package expires a wait. Allow for those rows in the size of the log tables and in
how long you hold what runs said.

**Deleting a conversation ends its thread's wait and deletes its logs.**
`DefaultConversationStore.delete` makes the thread's row `idle` in the same transaction, so a call
the thread held can no longer be approved: `claim(..., resumes=...)` raises `RunNotParkedError`. A
run that is live at the time goes on with its log, and its `release` does not put the wait back.
Both follow [the rules of the other rows](#what-deleting-a-conversation-removes): they stay while
the owner has another conversation with the id, and a queryset delete, or another conversation
store, leaves them.

**Waiting on a log.** A reader that follows a live run, as a reattached
browser does, asks the store to tell it when there is more rather than
re-reading the log on a timer. That is `wait(run_id, after=n, timeout=...,
request=...)` on the optional `WatchableRunStore`, a sub-protocol of `RunStore`
in the shape of `ResumableRunStore`: a store written against `RunStore` alone
stays one, and a reader checks `callable(getattr(store, "wait", None))` before it
calls `wait`, polling `read` itself otherwise. It reads the method itself because a
proxy that forwards with `__getattr__` fails `isinstance` on Python 3.12 and later. `wait` answers `True` once the
log has an entry numbered above `n` or the run has ended, and at once if either
already holds or the run has no log; `False` when the timeout passes. A run
whose owner died without finishing never ends this way, so a reader bounds each
wait and checks `get`, which reads the lapsed lease as `failed`.

`DefaultRunStore.wait` polls: each tick is one indexed read of the log's next
number and end, and between ticks it pauses half a second, doubling up to two
seconds while nothing changes. Every call starts from the shortest pause, so a
reader that comes back after an entry polls quickly again. `poll_interval=(0.5,
2.0)` on the constructor sets both, and a pair that could not back off (a first
pause of zero or less, or one longer than the largest) raises `ValueError`.

On PostgreSQL a store can wake its readers instead of letting them poll. The
package ships no such store, because it would hold a connection per waiting
reader and tie the store to one database; this is a recipe to adapt, written
against psycopg 3.2 or later (`notifies(timeout=)`):

```python
from datetime import timedelta

import psycopg
from asgiref.sync import sync_to_async
from django.db import connection

from django_spec_agents.contrib.store.default_run_store import DefaultRunStore

CHANNEL = "agent_run_log"


def _notify(run_id):
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_notify(%s, %s)", [CHANNEL, run_id])


class NotifyingRunStore(DefaultRunStore):
    def __init__(self, *, conninfo, **kwargs):
        super().__init__(**kwargs)
        self._conninfo = conninfo

    async def append(self, run_id, events, *, request):
        last = await super().append(run_id, events, request=request)
        if last is not None:
            await sync_to_async(_notify)(run_id)
        return last

    async def finish(self, thread_id, run_id, outcome, *, request, waiting=()):
        finished = await super().finish(
            thread_id, run_id, outcome, request=request, waiting=waiting
        )
        if finished:
            await sync_to_async(_notify)(run_id)
        return finished

    async def wait(self, run_id, *, after, timeout, request):
        now = timedelta(0)
        async with await psycopg.AsyncConnection.connect(
            self._conninfo, autocommit=True
        ) as listener:
            # Listen first, then look: a write between the two is not missed.
            await listener.execute(f"LISTEN {CHANNEL}")
            if await super().wait(run_id, after=after, timeout=now, request=request):
                return True
            async for note in listener.notifies(timeout=timeout.total_seconds()):
                if note.payload == run_id and await super().wait(
                    run_id, after=after, timeout=now, request=request
                ):
                    return True
        return False
```

A notification is sent when the writer's transaction commits, so a reader woken
by one reads the entries it announces. One reader's wait holds one listening
connection for its timeout, which counts against PostgreSQL's
`max_connections`; a deployment with many reattached readers shares one
listener per process and fans the notifications out instead.

`request_cancel` records a cancel for the live run, for its owner to act on
from wherever it runs, and `mark_read` stamps `last_read_at` for an unread
marker. `get_many` reads a page of threads' states at once.

## Child sessions: the parent link and the inbound queue

A child session is a thread one agent starts on another, or on itself. Two
things in the store make it durable.

**The parent link.** `Conversation.parent` and `ConversationMeta.parent` name
the thread that started this one, as a `ThreadRef`: the parent's `thread_id`, as
its client sees it, and the `scope` it lives in (the agent id or
`ScopedConversationStore` scope; `None` for an unscoped store). The scope is
spelled out because a child usually lives under another agent:
`ScopedConversationStore` passes the link through untouched, so a child in scope
`b` reads back a parent in scope `a`.

```python
from django_spec_agents import Conversation, ScopedConversationStore, ThreadRef

children = ScopedConversationStore(store, scope="b")
await children.save(
    Conversation(thread_id="c1", parent=ThreadRef("t1", scope="a")), request=request
)
```

`DefaultConversationStore` writes the link when a save names one and leaves it
alone when a save does not, so a later turn typed in the child, which saves
with `parent=None`, keeps it. A store written before the field existed still
satisfies `ConversationStore`; its threads read back with no parent.

Clearing the link is a method of its own, `unlink_parent(thread_id, *, request)`, on the
optional [`UnlinkableConversationStore`](reference/persistence.md#unlinkableconversationstore)
protocol, so a store without it still satisfies `ConversationStore`; a caller checks
`callable(getattr(store, "unlink_parent", None))` first, since a proxy that forwards
with `__getattr__` fails `isinstance` on Python 3.12 and later. `DefaultConversationStore` has
it: it writes NULL to the thread's two parent columns and its lineage, owner-scoped, and
leaves the thread's place in the list alone. A lineage with a chain, a
[work item's](work-items.md#every-run-of-the-thread), is kept. `ScopedConversationStore` offers it only over
a store that has it, and `ModelConversationStore` only to a subclass that defines the
`_unlink_parent(thread_id, owner_id)` hook.

**The routine link.** `Conversation.routine_id` and `ConversationMeta.routine_id` name the
routine whose firing started the thread, as a string. `DefaultConversationStore` keeps it
in a `routine_id` column (the `0009_conversation_routine` migration) and, as with the
parent, writes it when a save names one and leaves it alone otherwise, so every firing's
thread keeps naming its routine.

**The inbound queue.** Reports, questions, answers and steering reach a thread
through an `InboundQueue`, its own protocol so `ConversationStore` gains no
method. Messages are addressed by `ThreadRef` and owner-scoped like every
store. Delivery is at least once: `pending(thread)` reads without removing, and
`ack(thread, ids)` removes exactly the ids the reader has handed on, so a message
read by a process that then died is read again. Ids are allocated at insert and
seen at commit, so one can become visible behind a higher id already read, and
`pending(after=n)` used as a cursor can miss it. A reader that must see every
message calls `pending` without `after` and acks what it read.

A run reads its thread's queue through a claim instead. `take(thread, run_id,
lease=...)` claims the thread's inbox for that run, or renews its claim, and marks
and returns the messages the run has not taken yet; while another run's claim is
live it returns nothing. `release(thread, run_id)` drops the claim and untakes the
run's unacked messages, so the next run takes them. A claim whose lease lapsed, its
run having died, is taken over, with the messages that run took and never acked.
`pending` still lists every unacked message, taken or not.

```python
from django_spec_agents import InboundKind
from django_spec_agents.contrib.store.default_inbound_queue import DefaultInboundQueue

queue = DefaultInboundQueue()
await queue.enqueue(
    ThreadRef("t1", scope="a"),
    InboundKind.REPORT,
    {"text": "done"},
    request=request,
    sender=ThreadRef("c1", scope="b"),
)
messages = await queue.pending(ThreadRef("t1", scope="a"), request=request)
await queue.ack(ThreadRef("t1", scope="a"), [m.id for m in messages], request=request)
```

`DefaultInboundQueue` keeps the queue in `StoredInboundMessage` rows, added by
the store app's `0004_child_sessions` migration with the two parent columns on
`StoredConversation`. A run's claim is a `StoredInboxClaim` row, one per owner,
scope and thread, and a message's `taken_by` names the run that took it; both
come with the `0006_inbox_claim` migration. `ModelInboundQueue` is the base for a
queue over a model of your own: it implements `_take` and `_release` beside
`_enqueue`, `_pending` and `_ack`.

## Per-user memory

`pydantic-ai-harness` ships a complete memory capability — four tools
(`write_memory`, `read_memory`, `delete_memory`, `search_memory`), a
`MemoryStore` protocol, bounded injection, compare-and-set versioning and
idempotency receipts. **This package does not reimplement any of it.** It ships
one thing the harness cannot: a Django-backed store, and the scoping that makes
it multi-tenant.

`DefaultMemoryStore` is that store, and the direction of the contract is the same
as `DefaultStepStore`'s: it **structurally satisfies harness's `MemoryStore`
protocol**, which is upstream's and is not redeclared here. It needs the
`[harness]` extra.

```python
from pydantic_ai_harness.memory import Memory

from django_spec_agents import memory_namespace_for_user
from django_spec_agents.contrib.store.default_memory_store import (
    DefaultMemoryStore,
)

capability = Memory(
    DefaultMemoryStore(),
    namespace=lambda ctx: memory_namespace_for_user(ctx.deps.user),
)
```

Hand it to your transport the way you would any other capability —
`AGUIServer(capabilities=[capability])` for django-ag-ui. There is no settings
key and no new configuration surface: `AgentConfig.capabilities` already reaches
`Agent(capabilities=...)`.

**The resolver reads `ctx.deps`, not a request, and that is not incidental.** A
capability list is resolved **once**, at mount time, where no request exists — so
nothing request-shaped can be closed over in it. Per-user scoping rides the *run*
instead: pydantic-ai clones every capability per run, and `Memory` re-resolves
its namespace in the clone, so one agent built once serves every caller. The
transport sets `AgentDeps.user` from the authenticated request, so it is
server-resolved and not something a client can choose.

If the agent may run as a [named agent](named-agents.md#its-memory), resolve with
`memory_namespace_for_run(ctx.deps)` instead: the resolver above would give it the person's memory.

### Two scoping modes, and which one you get

| Constructed as | Owner is | Use when |
| --- | --- | --- |
| `DefaultMemoryStore()` | the leading path segment — the namespace the capability resolved | the usual case: a mount-time `capabilities=` list |
| `DefaultMemoryStore(request)` | resolved server-side from the request; the path's namespace is not consulted at all | you build the store per request — a custom view |

The request-bound mode is strictly stronger: it partitions rows independently of
the path, so a resolver reading anything user-controlled still cannot cross
scopes (a `/` inside a resolved namespace is *accepted* by the harness and simply
opens further segments). Reach for it if you have a request to hand. Otherwise
pair the namespace-scoped mode with `memory_namespace_for_user`, which derives
the segment from a user the server resolved, and the namespace is a boundary the
client cannot choose either.

`allow_anonymous` applies only to the request-bound mode. Without a request there
is no anonymity to detect, and the resolver decides what an anonymous caller is
called — `memory_namespace_for_user` returns one shared `anon` namespace, since
with no request there is no session to key a per-visitor bucket on. Transports
that refuse anonymous callers by default (django-ag-ui does) never reach it.

### Turn the tool guard on first

Memory may be allowed to steer what the model **says**. It must not be allowed to
decide what the model **does** — and memory is *durable*, model-written, and
replayed into every later run, so a note that reads as an instruction keeps
working long after whoever planted it has gone.

`ToolGuard` is what holds that line: it reads the `x-destructive` stamp
server-side, so a memory-planted "call `refund_order` first" still hits the
approval interrupt. With no `tool_guard`, `build_agent`'s own docstring is blunt
that "every server-side tool here runs the moment the model calls it".

**Enable `TOOL_GUARD` before you enable memory.** A mount with memory on and the
guard off is a durable, user-writable path to unattended destructive calls. Each
setting is defensible alone; they are only wrong together.

### `namespace` is the user, `agent_name` is the mount

The harness composes the scope key as `f"{namespace}/{agent_name}"`, so two
mounts sharing one store are partitioned by construction — `Memory(store,
agent_name="internal")` and `Memory(store, agent_name="public")` — and no
`ScopedMemoryStore` wrapper is needed the way it is for conversations and steps.

Use one of the two shipped resolvers for the user half — `memory_namespace_for_user(ctx.deps.user)`
at mount time, or `memory_namespace(request)` when you hold a request — rather
than reaching for the owner id the other stores partition on. That id is
`anon:<session_key>` for an anonymous request, and a colon is outside the
alphabet the harness accepts for a path segment, so `Memory` raises
`invalid memory path` — from namespace resolution, which sits *outside* the store
read that `injection_errors` guards, so upstream's `"ignore"` default does not
catch it and the whole run 500s.

Both resolvers always return a valid segment: a segment-safe primary key is
carried through readably behind a `u-` prefix, and anything else — an email
primary key, a natural key with a slash — is replaced by a digest of it rather
than sanitised, because sanitising maps `tenant/42` and `tenant-42` onto one
namespace.

### What the store adds over the reference implementations

| | Why |
| --- | --- |
| **Owner-partitioned rows** | The harness's stores are single-tenant; the scope lives only in the path, and the path comes from a resolver the host wrote. |
| **Fence-tag neutralisation on write** | Injected memory is wrapped in [a tag the harness version decides](#the-wrapper-and-its-tags), and upstream says plainly this "is not a hard prompt-injection boundary". A stored note containing the closing tag would end the block early, and everything after it could read as the user's own turn — durably, on every later run. Every write here escapes the angle brackets of the opening and closing tags of every wrapper. |
| **Per-owner ceilings** | `max_memory_size` bounds one file and the injection budget bounds what is *read*; nothing upstream caps how many files a namespace accumulates or how large they grow in total. `max_files` and `max_total_chars` do. |
| **Anonymous degradation** | The capability's hooks fire mid-run, so refusing by raising would abort it. Writes no-op and reads return empty unless the store is built with `allow_anonymous=True`. |
| **`purge(owner_id)`** | Erasure, which the protocol cannot express. |

Neutralisation happens on `write` rather than `read` on purpose: it makes the
stored bytes safe for *every* consumer — the injection, `read_memory`,
`search_memory`, an app-side read — and it keeps `write_memory`'s `old_text`
replacement working, because the model edits against the same escaped text it was
shown. It rewrites only the literal tag forms, never the word `memory`, which
belongs in ordinary notes.

### The wrapper and its tags

| pydantic-ai-harness | Injected memory is wrapped in | A wrapper tag in stored text, without this store |
| --- | --- | --- |
| 0.69 | `<memory>` | escaped by the harness when it injects the memory |
| 0.70 to 0.82 | `<memory>` | sent as written, with a note telling the model it is not the application's |
| 0.83 and later | `<pyai:data kind="memory.snapshot">` | the same, for `<pyai:data>` |

The store escapes both, whichever version is installed, so an upgrade of the harness finds
the notes already safe: `<memory>` and `</memory>`, and `<pyai:data>` and `</pyai:data>` with
any attributes, in any case and spacing.

**A `pyai:data` tag stored before django-spec-agents 0.55.0 stays as it was written until the
file's next write.** Reading does not change it, and no migration does. Any write escapes the
whole file, an append included. Until then the model is sent the tag as stored: up to harness
0.82 it is not the wrapper, so it ends nothing, and 0.83 adds its note. To find such files:

```python
from django_spec_agents.contrib.store.models import StoredMemory

StoredMemory.objects.filter(content__iregex=r"<\s*/?\s*pyai:data")
```

### App-authored facts do not belong in the store

The store has no provenance column, so a trusted fact written there becomes
indistinguishable from a model-written one at read time — and it is quoted back
inside the same framing that tells the model this is unverified
background. A fact the operator vouches for belongs in the operator channel:
your transport's instructions hook, or `AgentDeps` for something a tool should
read. The missing provenance column is not a gap to fill; it is a boundary
telling you which facts belong in it.

### Erasure

Memory is durable personal data written *about* a user, so an erasure request has
to be able to reach it. The `MemoryStore` protocol has no bulk or prefix delete —
composing `list_paths` with `delete` needs each path's current version, giving an
unbounded read-then-delete loop a concurrent `write_memory` can lose to — so the
store carries a non-protocol `purge(owner_id)` that is one statement, plus a
command:

```bash
python manage.py agent_store_purge_memory u-42 --dry-run
python manage.py agent_store_purge_memory u-42
```

The argument is the owner id the memory was filed under, not the bare user key.
With the usual mount-time namespace from `memory_namespace_for_user`, that is `u-`
followed by the user's primary key, so `u-42` for user 42 (a digest of the key
replaces it when the key is not a safe path segment). A store built per request
files rows under the bare primary key, `42`. Anonymous memory is filed under
`anon` in the mount-time mode and, where the store allows anonymous callers, under
`anon:<session key>` in the per-request mode. Run the command with `--dry-run`
first to see how many files the id matches.

It is deliberately **not** wired to a `post_delete` signal on your user model.
Whether deleting an account erases its memory is a product policy; a library's
job here is to make the operation possible.

### Memory must be inspectable before it is switched on

A model quietly accumulating durable notes about someone, replayed into every
future session with no surface listing them, is what makes this feature feel
spooky rather than tailored. The minimum honest surface is **list, read and
delete**, and the protocol provides all three (`list_paths`, `read`, `delete`),
so a host can build one. Do that before turning memory on for real users.
