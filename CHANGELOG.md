# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.83.0] — 2027-01-01

### Changed

- **Breaking: the person who answers for a named agent is its steward, no longer its sponsor.** Every
  name changes, and no old name works: `steward` for the foreign key `sponsor` on your
  `AbstractNamedAgent` model, `steward_valid` for the policy's `sponsor_valid`, `needs_steward` for the
  error code `needs_sponsor`, `disable_agents_without_steward` for `disable_unsponsored_agents` and its
  module, and `NamedAgentResolver.steward_id` for `sponsor_id`. **If you have a named agent model, you
  have to do this when you upgrade, or none of its agents acts:**
    1. Rename the field on the model and the method on the policy, and wherever else your code says
       them.
    2. Run `manage.py makemigrations` and **answer `y` when it asks whether the field was renamed**. Django
       asks only when nothing else about the field changes, so leave its `related_name` and the like for
       a second migration. The migration must have a `RenameField`. If Django did not ask, or with
       `--noinput`, it removes the column and adds an empty one, and you lose who answers for every
       agent: delete it and make it again.
    3. Run `manage.py migrate`. Processes on the old code fail on the model's table from then until they
       restart. To deploy with both running, put `db_column="sponsor_id"` on the new field: the
       migration then runs no SQL.

  **With django-ag-ui, upgrade it to 0.152.0 in the same change**: 0.151.0 and older query `sponsor`.

  `manage.py check` refuses a model with no `steward` (`E007`, whose hint names the rename) and a policy
  that still has `sponsor_valid` (the new `E012`), even beside a `steward_valid`. Such a policy also
  raises `ImproperlyConfigured` each time it would be asked, since a server need not run the checks, and
  so does a subclass of `NamedAgentResolver` that still has `sponsor_id`. A
  reason already written, on a paused agent or a work item, keeps the old word. See [Coming from
  sponsor](https://artui.github.io/django-spec-agents/named-agents/#coming-from-sponsor).

## [0.82.0] — 2027-01-01

### Added

- **A task handed to a named agent shows the agent's name, not only its handle.** The
  `ChildSessionReceipt` that `delegate_to` returns has a new optional field, `shown_name`. A child's
  report and its question say who sent them: `agentHandle` and `shownName` in the `task` metadata,
  and `agent_handle` and `shown_name` on the `<task_output>` and `<task_question>` tags. `agentName`
  is still the id of the child's mount. The keys are there only for an agent whose `shown_name()` says
  more than its handle; for any other agent every payload is as before, and so is the receipt of
  `start_session`. The name is escaped on the tag and kept on one line. `report_frame` takes
  `agent_handle` and `shown_name`. `AgentCharter` has an optional `shown_name`, keyword-only: **a
  resolver of yours that builds its own charter has to set it** for its agents' reports to say a name.
  `ChildSessionReceipt` is now a pydantic dataclass, which checks no
  types. **A subclass of it with fields of its own has to be a `pydantic.dataclasses.dataclass`**, or
  its payload leaves those fields out. Any other host owes nothing. See [Marking what no user
  wrote](https://artui.github.io/django-spec-agents/child-sessions/#marking-what-no-user-wrote).
- **The label on a managed skill or widget can say more than who manages it.** `Managed` takes three
  more fields, all optional: `reason`, a sentence or two of plain text; `link`, a new
  `ManagedLink(url, label)`, exported from the root; and `custom`, your own keys for your page.
  `who_manages` reads a lazily translated text in the language active now. It leaves out a link whose
  `url` is not absolute `http` or `https`, or whose `label` is blank, keeps the rest of the label, and
  logs an error that does not repeat the `url`. **To use them, answer them from your policy's
  `managed`**: a policy that sets only `by` gets the answer it got before. `reason`, `link` and `custom`
  are now names of `Managed`: a subclass with a field of that name gets its value back, a lazy text as `str`, and
  **a subclass with a property of that name has to rename it**. See [Saying who manages a
  skill](https://artui.github.io/django-spec-agents/skills/#saying-who-manages-a-skill).

### Fixed

- **An `async def` optional hook on a skill policy, or `managed` on a widget policy, gets a clear
  answer.** These hooks are sync, asked during a save or once for each row. Each async one
  is now closed and logged as an error that names it. An async
  `name_taken` refused every name as taken: the write is now refused with an `InvalidSkillError` that
  says the name cannot be checked. An async `place` saved the skill in another scope than was asked:
  the write is now refused, with field `scope`, and the tools still say the scope that a sync `scope`
  tells. An async `scope` labels nothing and moves nothing, and
  the skill tools no longer put a coroutine in their answer. Where the policy has an async `scope` and
  a sync `place`, `create_skill` with a `scope` worked and is now refused too. An async `managed`,
  `reserved_names` or scanner `scan` raised an `AttributeError` or a `TypeError`: now the row has no
  label, and the write is refused. An async `refresh_interval` of a widget policy raises
  `ImproperlyConfigured`, which names it, where it raised a `TypeError`. A policy whose hooks are sync
  behaves as before. See [Hooks are sync](https://artui.github.io/django-spec-agents/skills/#hooks-are-sync).
- **A store that overrides `save` alone no longer offers `save_existing`**, which wrote a thread without
  calling that `save`, and so without what it does, such as redacting text. This is for a subclass of
  `DefaultConversationStore`, or of a `ModelConversationStore` with a `_store_existing` hook. To offer it
  again, override `_store_existing` or `save_existing` beside `save`, or make the change in `_store`.

## [0.81.0] — 2027-01-01

### Added

- **A named agent has instructions of its own**: `instructions` on `AbstractNamedAgent`, optional, up
  to 20,000 characters (`MAX_INSTRUCTIONS_LENGTH`). The model gets them in every run the agent makes,
  a mention, a work item, a routine or a child session, once and after your configuration's. They
  grant nothing: permission checks, approvals and the charter answer as before. Override
  `instructions_intro()` to word the sentence that introduces them. Give your policy a `scanner`, as
  `NamedAgentScanning` describes, to leave flagged text out of a run. An `Agent` you build without
  `build_agent` needs a `CharterGuard` to send them. **A host with a named agent model owes a
  migration**: run `makemigrations` and `migrate` before the new code serves, and create no agent from a
  process on the old version after that. A host going straight
  from 0.79.0 to 0.81.0 needs one migration for `name`, `description` and `instructions` together.
  Agents without instructions run as before. If your model already has an `instructions` of its own,
  yours is kept and its text is now sent to the model: rename it if it holds anything else. See [Its
  instructions](https://artui.github.io/django-spec-agents/named-agents/#its-instructions).
- **People can create, edit, limit, pause and resume named agents, under your policy.**
  `create_named_agent(model, request, draft, agent_id=...)`, `update_named_agent`, `set_agent_limits`,
  `enable_named_agent` and `disable_named_agent` ask `can_write`, and import from
  `django_spec_agents.named_agents`. Each writes only its own fields, so an old copy never resumes a
  paused agent. The server makes the handle from the name. **To let people create agents, add to
  your policy** `new_agent(request)`, which answers an unsaved agent with its sponsor, and
  `provision(request, agent)`, which makes the account it acts as and sets `identity_key`. The agent and
  its account are saved together or not at all. With `contrib.agent_users`, call the new
  `create_agent_user(identity_key)` there: a user with no password and no permissions. Two more methods
  are optional: `can_set_limits(request, agent)`, without which nobody sets what an agent spends or may
  use unasked, and `after_write(request, agent, change)`, to record who changed it. A policy without
  them works as before, and lets nobody create one. If yours has a method of one of these names for
  something else, rename it. See [Let people create and edit
  them](https://artui.github.io/django-spec-agents/named-agents/#let-people-create-and-edit-them).
- **The approval card of a routine that runs as a named agent shows the agent's name**, with its
  handle beside it: `the named agent 'Weekly report' ('weekly-report-7f3a9c21b04e')`. Without a name,
  it shows the handle alone, as before.

### Fixed

- **An `async` yes/no method on any policy no longer counts as a yes.** These methods are sync, and
  the coroutine that an `async def` returns is truthy. 0.80.0 fixed connector policies. It also
  passed `can_write` on a routine, skill or widget policy, a routine
  policy's `can_run`, a named agent policy's `can_delegate` and `sponsor_valid`, a widget policy's
  `allows_shared_snapshot` and `keeps_viewer`, and `UrlPolicy.address_allowed`, which let a
  connector reach any address. It also passed the `authorize` predicate of a view, and the
  `visible` of `Guides`. Each now counts as a no. Make the method a plain `def`, before you
  upgrade where routines run: their sweep pauses a routine that is refused and disables an agent
  with no valid sponsor.
- **The clean-up loop for threads deleted before 0.77 finds a thread with no steps.** The loop on the
  storage page gathered threads from run rows, snapshots, step events and queued messages only, so a
  deleted thread that had a run log or a wait and none of those stayed `waiting` and kept its log.
  It now gathers run logs and waiting `StoredThreadRun` rows too. **If you already ran the loop and
  keep run logs, run the new one again.** It now also reaches a mount that records runs here and no
  steps, so if that mount keeps its conversations elsewhere, leave its threads out. See [Cleaning up
  after threads already
  deleted](https://artui.github.io/django-spec-agents/storage/#cleaning-up-after-threads-already-deleted).

### Documentation

- **The Quickstart shows how to run a spec's own checks before the person is asked.** A second
  `SpecToolset`, over the same spec with a service that does nothing, answers a wrong argument, a
  missing row and a refused caller before a write is put to anyone. The page says what still ends
  the run and what runs once more. See [The spec's own
  checks](https://artui.github.io/django-spec-agents/spec-tools/quickstart/#the-specs-own-checks).
- **The storage page and the docstring of `DjangoSessionConversationStore` say what it does not
  keep.** Django saves the session before a response's first byte, so a thread saved while the
  response streams is lost, and a chat that streams loses its thread after every run. Both said that
  it is kept as long as the session, and the page called the store good for a small deployment. Use
  a model-backed store such as `DefaultConversationStore` for such a chat. Nothing in the store
  changed.

## [0.80.0] — 2027-01-01

### Added

- **A thread can be saved only if it still exists, or only if nobody changed it since it was read.**
  `save` makes a deleted thread anew and replaces what another request saved in between. From the new
  optional protocol `ConditionalConversationStore`, `save_existing(conversation, request=...,
  unchanged_since=read)` writes only while the thread exists and its messages are the ones in
  `read`, and answers whether it wrote. Leave `unchanged_since` out to ask only that the thread exists.
  `DefaultConversationStore` has it, `ScopedConversationStore` over a store that has it, and a
  `ModelConversationStore` subclass that defines `_store_existing`. `save` is unchanged, and a store
  without the method is still a `ConversationStore`, so check
  `callable(getattr(store, "save_existing", None))` first. See [Saving a thread only if nobody changed
  it](https://artui.github.io/django-spec-agents/storage/#saving-a-thread-only-if-nobody-changed-it).
- **A thread stops waiting on page tools once their results are given, without a run.** A detached run
  that parked on the page's own tools kept its thread `waiting` until the next run, even when the
  page had stored every result. `DefaultRunStore` has `settle_waiting(thread_id, run_id,
  tool_call_ids, request=...)`, from the new optional protocol `SettlingRunStore`. It drops those calls
  from the wait, and the thread is `idle` when none is left. An approval or a question is never
  dropped. It answers `False` and changes nothing while a run holds the thread or when another run
  came last. `last_run_id` stays, and the run can still be resumed once with `claim(...,
  resumes=...)`. A store without the method is still a `RunStore`, so check
  `callable(getattr(store, "settle_waiting", None))` first. See [Run status and event
  logs](https://artui.github.io/django-spec-agents/storage/#run-status-and-event-logs).
- **A skill or widget policy can say who manages a row.** Add `managed(request, row)`, returning
  `Managed(by="Northwind")` or `None`, for a transport to show "Managed by Northwind".
  `who_manages(policy, request, row)` asks whichever policy it is given; both import from
  `django_spec_agents`. `WidgetPolicy` answers `None` until you change it, and a skill policy with
  the method satisfies the new `SkillManaging`. A policy without the method works as before. It is
  a label and locks nothing: `can_write` still decides every edit. If your policy already has a
  `managed` of its own for something else, rename it. See [Saying who manages a
  skill](https://artui.github.io/django-spec-agents/skills/#saying-who-manages-a-skill).
- **A named agent has a name and a description for people to read**: `name` (120 characters) and
  `description` (300) on `AbstractNamedAgent`, both optional. `agent.shown_name()` answers the name,
  or the handle where there is none. Override it to add a company or to translate it. The handle
  stays what a mention, memory, spending and work items go by. **A host with a named agent model owes
  a migration**: run `makemigrations` and `migrate`, which add the two columns, empty, to your own
  table. The agents you have work unchanged. Migrate before the new code serves, and create no agent
  from a process on the old version after that: its insert fails on most databases, since it does not
  fill them. If your model declares a `name` or `description` of its own, yours is kept and that
  column needs no migration. One from a base listed after `AbstractNamedAgent` is replaced: list that
  base first. See [What
  people read](https://artui.github.io/django-spec-agents/named-agents/#what-people-read).
- **A connector policy can permit "always allow" by what a tool is, such as for reading tools only.
  Opt in: add `can_always_allow_tool` to your policy.** `can_always_allow_tool(request, connector,
  tool)` is given the stored `ApprovedTool`, where `can_always_allow` is given a name. It is asked in
  place of `can_always_allow` when a run is built and before each call, and a tool with no stored
  entry asks. Test `tool.read_only is True`: `None` is an approval that recorded nothing. The new
  `connector_can_always_allow(policy, request, connector, tool)` asks whichever method a policy has,
  for a screen that offers the choice. `ConnectorPolicy` does not require the method, and a policy
  with it still defines `can_always_allow`. django-ag-ui wraps your policy and, as of 0.147.0, does
  not pass the method on, so it has no effect there until a django-ag-ui release does. See [Always
  allow for some tools
  only](https://artui.github.io/django-spec-agents/connectors/#always-allow-for-some-tools-only).

### Fixed

- **An `async` `can_write` or `can_always_allow` on a connector policy no longer counts as a yes.**
  Both methods are sync, and the coroutine that an `async def` returns is truthy, so a tool in
  `always_allowed_tools` ran without asking. Now the call asks. Make the method a plain `def`.

### Documentation

- **The Connectors page says which django-ag-ui releases pass your policy's optional methods on**:
  `recheck_call` from 0.139.0 and `unavailable_reason` from 0.140.0. It said that none did.

## [0.79.0] — 2026-12-31

### Changed

- **`LoggingAuditLogger` prints only the error's class names for a connector's failed call**, such as
  `error=McpError`, where it printed the message, which can quote a URL that holds a key. It goes by
  the event's `connector_id`, so any other tool's line is as before. The `AuditEvent` keeps the
  message: read it in an audit logger of your own. An alert that matches a connector's message in
  this log has to match the class name instead.
- **A replay logs a connector that fails to close on
  `django_spec_agents.connectors.connector_toolset`**, as `did not close cleanly`, not as `Closing
  toolset ... after a replay failed`. `async with` on a toolset from `connector_view_toolset` no
  longer raises that failure.
- **The `[connectors]` extra needs `fastmcp-slim` 4.0.6 or later**, where it took 4.0.0. Before it,
  beside `pydantic-ai-slim` 2.83 or earlier, a run cancelled while a connector's session was closing
  finished instead of ending as cancelled.

### Fixed

- **A connector whose server dies before or during a call no longer ends the run.** The failure
  policy turned the failed call into a result, but the session failed again as it closed, and that
  ended the run. A failure to close is now logged as a warning, with class names and no message. It
  no longer replaces an error the run was already raising, and a cancellation still propagates.

### Documentation

- **The Connectors page warns that `httpx2` logs the whole URL of every request at `INFO`**, a key
  in it included, and shows the setting that turns it off. See [What the HTTP library
  logs](https://artui.github.io/django-spec-agents/connectors/#what-the-http-library-logs).

## [0.78.0] — 2026-12-31

### Added

- **`WorkQueue(enforce_budget=True)` holds a work item to its `budget`.** It is off by default, and
  the amount then stays a value you only read. On, all runs of the item's thread share one total, a
  run after an approval and one the person types included, and `charter_run_usd` still bounds each
  run. A first run that spends it ends the item `failed` with a `reason`, and the parent thread is
  told. An item whose budget is zero or less is refused, with the new `WorkRefusedError` code
  `budget`. The total is counted in the named agent model's `spend_store()`, and `manage.py check`
  reports the new `django_spec_agents.E011` when there is none. The thread's stored lineage holds the
  budget, so there is no migration, and a transport that calls `act_as_stored_chain` on every run, as
  django-ag-ui does, needs no change. Turn it on once every process runs this release: an older one
  does not count its runs, and can save a thread's lineage without the budget. See [Hold the work to its
  budget](https://artui.github.io/django-spec-agents/work-items/#hold-the-work-to-its-budget).
- **`agent_store_prune_runs --older-than 90d` deletes what the runs of old threads stored**: their
  run rows, snapshots with their retry keys, step events and tool effects, which were kept until the
  thread was deleted. A thread's runs go together, once its last activity is older than the age, and
  never while it waits for an answer, has a live run or has a live approval claim. Memory receipts
  older than the age go too. Conversations, run logs and approval claims stay. The age is required,
  `--dry-run` prints the same counts, and nothing is pruned unless you run it. No run of a pruned
  thread can be resumed or forked, and a surface it drew can no longer be saved. See [Pruning the runs
  of old threads](https://artui.github.io/django-spec-agents/storage/#pruning-the-runs-of-old-threads).

### Changed

- **`DefaultStepStore.register_run` raises `ValueError` for a record whose `registration_id` is not
  the stored run's**, where it overwrote the run. harness already refused such a run when it saw it
  stored; now two that start at the same moment under one `run_id` cannot both take it. A record
  with no `registration_id` still overwrites.
- **A snapshot or an event you read from `DefaultStepStore` carries its `idempotency_key`**, which was
  `None`. Code that changes one it read and saves it again must set `idempotency_key=None` on the
  copy, or the store drops it as a repeat. harness's own stores do the same.
- **Replace the workers before the processes that queue work**, and stop every old worker before the
  first new one starts, since a worker queues starts too. A start queued by this release for a
  thread with a lineage, such as a child session's, is refused by an older worker, also with
  `enforce_budget` off: `ChildLineageRecord` has a new field, `budget`, that it does not know. See
  [Upgrading to 0.78](https://artui.github.io/django-spec-agents/storage/#upgrading-to-078).
- **Run `migrate` before you start the new processes**: `0018_step_retry_keys` adds columns to
  `StoredRun`, `StoredStepEvent` and `StoredSnapshot`, and the table `StoredSnapshotKey`. A process
  of the old release works on the new schema, without the fix below. A unique constraint on
  `StoredStepEvent (owner_id, run_id, idempotency_digest)` replaces its index on
  `(owner_id, run_id)`. Building it reads every row, and on PostgreSQL the three tables can be
  neither read nor written until the migration commits.
- **`StoredStepEvent` and `StoredSnapshot` have an index on `(owner_id, conversation_id, run_id)`**,
  added by `0019_index_steps_by_conversation`. Pruning or deleting a thread read every step event and
  snapshot of its owner to find the thread's own. On PostgreSQL neither table can be written while its
  index is built.

### Fixed

- **A step event, a snapshot or a run registration sent twice is stored once.** harness sends a key
  with each, so that a retry has one effect, and `DefaultStepStore` dropped the key. A retried event
  was a second row, a retried snapshot could replace a newer one, and a retried registration failed
  with `run_id ... is already in the store`, which stopped a run under a durable engine. The store
  now keeps `StepEvent.idempotency_key`, `ContinuableSnapshot.idempotency_key` and
  `RunRecord.registration_id`, and returns them when it reads. A snapshot's key outlives the
  snapshot, and deleting a thread deletes the keys of its runs. A write with no key is stored as
  before. See [A write sent twice is stored
  once](https://artui.github.io/django-spec-agents/storage/#a-write-sent-twice-is-stored-once).

## [0.77.0] — 2026-12-31

### Added

- **`DefaultStepStore.list_newest_runs(limit=..., run_id_prefix="")` returns only an owner's newest
  runs**, newest first, each as a `ListedRun` of its record and the snapshot a resume would start
  from. It takes two queries and returns at most two rows a run. Without a prefix, what it reads no
  longer grows with the owner's runs, as it does with `list_runs`, which is unchanged. The prefix,
  for a store that several mounts share, is applied before the limit; with one that few or no runs
  have, PostgreSQL searches all of the owner's runs. It is not in harness's `StepStore`, so a store
  of your own may leave it out.
  See [Only an owner's newest
  runs](https://artui.github.io/django-spec-agents/storage/#only-an-owners-newest-runs).

### Changed

- **An approval claim has a table of its own, `StoredApprovalClaim`.** It was a `StoredToolEffect`
  row, so deleting old tool effects could let an approved call run twice. **Run `migrate`, then
  replace the old processes**: `0016_approval_claims` moves the claims and makes the database refuse
  one in the old table, so an approval sent to a process still on 0.76 fails without running its
  call, and can be sent again. The four `ApprovalClaiming` methods are unchanged. A query of your own
  for `approval_claimed` or `approval_settled` reads the new table instead. `migrate
  django_spec_agents_store 0015` goes back. See [Upgrading to
  0.77](https://artui.github.io/django-spec-agents/storage/#upgrading-to-077).
- **A connector's call that fails, in a run or a widget replay, is logged without its message or
  traceback**, since either can quote a URL that holds a key. In a run, the
  `django_pydantic_agent.failure` line is still an error that names the tool, and now ends with the
  error's class names and where it was raised. The failed result no longer has the error as its
  `__cause__`. An audit logger that raises over a connector's call, and a widget replay that fails
  to open, call, list or close a connector's toolset, log the same, with no message or traceback.
  Any other tool keeps its full traceback, and an audit record still holds the message. See [What
  is written about a
  failure](https://artui.github.io/django-spec-agents/connectors/#what-is-written-about-a-failure).
- **The store's indexes match its queries** (`0017_indexes_match_queries`). A thread's runs are
  found by a new index on `StoredRun (owner_id, conversation_id, started_at)`, not by reading all of
  the owner's runs. Dropped, each covered by a unique constraint that starts with the same columns:
  the foreign key indexes of `StoredMessage.conversation`, `StoredRunEvent.log` and
  `ConversationAttachment.conversation`, and `StoredToolEffect (owner_id, run_id)`. Also dropped:
  `StoredAttachment (owner_id, -created_at)`, which no query of this package uses; if a query of
  yours does, add the index back. **`migrate` takes locks**: building an index on a large table
  blocks writes to it, as adding a dropped one back does. On PostgreSQL the three foreign keys are
  also re-created, which reads every row, and the tables the migration changes can be neither read
  nor written until it commits.
- **The conversation list's index is on `(owner_id, scope, -updated_at)`**, since every list
  filters on both, and `0017_indexes_match_queries` drops the one on `(owner_id, -updated_at)`.

### Fixed

- **Deleting a conversation also deletes what its runs stored.** `DefaultConversationStore.delete`
  left the text of the thread in the snapshots, step events, tool effects, run rows, run logs and
  queued messages. They now go in the same transaction, with the last conversation the owner has
  with that id in any scope, so a run of a deleted thread can no longer be resumed. A run that is
  live goes on and keeps its own rows, approval claims stay, and a fork keeps its runs. Only a
  conversation saved in `StoredConversation` is counted: a thread with that id that is not saved
  there, because it is kept elsewhere or because its first run has not saved it yet, is not
  counted, so its run rows, its run logs and its queued messages are deleted too, and the call it
  waits on is cleared; a live run under a `DefaultRunStore` lease keeps its own rows and its log,
  but not the messages queued for it. In a store with
  no `scope`, this also holds for the part after the `:` of an id that has one (deleting `order:42`
  clears an unsaved thread `42`). A `ScopedConversationStore` over a store with a `scope=` leaves
  what its threads' runs stored to the loop below. A thread whose id has a `:`, in a store with no
  `scope`, now ends its own wait too. **Rows of threads deleted before this release stay until you
  remove them**: the page has a loop for it over the new `delete_thread_records`. See [What
  deleting a conversation
  removes](https://artui.github.io/django-spec-agents/storage/#what-deleting-a-conversation-removes).
- **`StoredMemory.updated_at` moves when a memory is rewritten.** `DefaultMemoryStore` rewrote the
  row without setting it, so it kept the time the memory was created. A row rewritten before this
  release keeps the old date until its next write.

## [0.76.0] — 2026-12-30

### Changed

- **The floor is now django-service-specs 0.53.0**, where `ServerArguments.withheld` takes a path
  to a field inside an argument, such as `address.secret` or `lines.secret`.
- **The moving page says a `call_seeds` override may return an offline view for a route capture.**
  It said to return no view. From django-spec-rest 0.26.0, `DRFPermissionCheck` fills the
  `route_reads` an offline view does not hold.

### Fixed

- **A tool no longer offers a field that `tool_server_arguments` withholds by path.** The value a
  model sent was dropped, but the tool's schema still asked for it, in an object, a list and a
  `many` spec's rows. The field now leaves the schema at its own depth, and the dropped path is
  logged at `WARNING` beside the dropped names, never the value. A `json_schema` fragment is cut
  only under `properties` and a single-schema `items`: what it writes in any other keyword, such
  as `anyOf`, `$ref`, `additionalProperties` or `examples`, is advertised as written, so leave the
  field out of those. See [Arguments the server
  supplies](https://artui.github.io/django-spec-agents/spec-tools/spec-registry/#arguments-the-server-supplies).
- **The instructions no longer name a sort that the server binds or withholds.** A list tool's
  `ordering`, or its `FilterSet`'s own sort, left the schema but stayed in the conventions block,
  so the model was told of an argument no tool offered.
- **With a read replica, whatever decides a delete in the attachment store is read from the database
  it writes.** A replica that lagged could cost a saved widget a file it shows, or an attachment the
  stored file it shares with a deleted one, or leave a file or a widget's reference behind. This
  covers `DefaultAttachmentStore.delete`, `keep_for_widget` and `release_widget`, the check for
  another attachment sharing a stored file, and `agent_store_prune_attachments`, its `--dry-run`
  counts included, which also asks for each widget row on its own model's write database.
- **With a read replica, a run log is judged stale on the database it is deleted from.** One that
  lagged could cost a live run or a waiting thread its log. `agent_store_prune_run_logs --dry-run`
  counts from the same database.

## [0.75.0] — 2026-12-30

### Changed

- **An always-allow older than the read-only record holds only while the tool is said to only
  read.** An approval stored before `ApprovedTool.read_only` existed, or by code that did not set
  it, ran unasked whatever the server said, so a tool that had changed from reading to writing was
  taken as what the person agreed to. It now asks unless the run's listing says read-only, and a
  listing with no hint does not. Nothing is written, so a later change asks too. An approval saved
  as `False` still runs unasked. After the upgrade, each always-allowed tool that has such an
  approval and does not say it only reads asks. A plain yes writes nothing, so it asks at every
  call until someone answers with *Always allow*, or an editor approves the tool again, and a
  routine that uses one waits for a person until then. No migration. **A host needs django-ag-ui
  0.139.0 and agents-web-components 0.83.0 first**, and this package cannot require either. An
  earlier django-ag-ui saves *Always allow* from the approval card without the hint, so the tool
  would go on asking at every call. With earlier web components a tick on a tool already in the
  always-allow list renews nothing, and the tool asks at every run until the connector is saved
  from the tools screen. See [Approval on every
  call](https://artui.github.io/django-spec-agents/connectors/#approval-on-every-call).

### Fixed

- **A connector's failure is logged and audited without the error's message**, which can quote a
  URL that holds a key. The warnings for a connector that leaves a run and for a check before a
  call that raises no longer carry a traceback; they end with the class names of the error and of
  what is behind it, and the file name and line it was raised at, such as `RuntimeError,
  ConnectError (raised at client.py:41)`. The error logged when a view call's audit logger raises
  does the same. `AuditEvent.error` for a view's failed call holds the same in place of the class
  name and message, except for a call this library refused itself, which keeps its words. An audit
  logger or log alert that matched on the message needs the class name instead. What a run does,
  what the model reads and what `call_tool_for_view` raises are unchanged, and so is the record of
  a model's call. See [What is written about a
  failure](https://artui.github.io/django-spec-agents/connectors/#what-is-written-about-a-failure).
- **The thread that asked for queued work hears when its run never began.** A `runner` that raised
  before building the run, such as one whose throttle refused it, left the item `failed` and its
  parent thread with no report, as could one that returned a failed stop without having run it.
  With `queue`, `run_work_item` now sends the parent one `failed` report. The `reason` of such an
  item, stored and sent, ends "None of it was done." in place of "Part of it may have been done.".
  A cancelled worker still reports nothing, and the work is not tried again. A runner that calls
  `act_as_stored_chain` outside the context of its `run_to_first_stop` call now has a refusal there
  reported twice. See [When a run never
  began](https://artui.github.io/django-spec-agents/work-items/#when-a-run-never-began).

## [0.74.0] — 2026-12-28

### Added

- **A refused routine says which field broke which rule.** `InvalidRoutineError` carries `field`,
  the `RoutineDraft` field at fault, `code`, one of the new `ROUTINE_REFUSAL_CODES`, and `params`,
  the values a reworded message needs, such as `limit`. All three are optional when you raise it
  yourself, and every message reads as before. See [Wording a refusal
  yourself](https://artui.github.io/django-spec-agents/routines/#wording-a-refusal-yourself).
- **`build_toolset_catalog(toolset)` gives the catalog entries of one `FunctionToolset`**, with no
  run in sight, so a transport can label the cards of tools it attaches itself, such as the
  routine tools. See [What the catalog does not
  cover](https://artui.github.io/django-spec-agents/tools/#what-the-catalog-does-not-cover).
- **A project can change its own rows in the transaction that deletes or unlinks a thread.**
  Override `conversation_deleted(thread_id, owner_id)` and `conversation_unlinked(thread_id,
  owner_id, parent)` on a subclass of `DefaultConversationStore`. Each does nothing by default,
  and is called once for each thread the store changed, never for a missing thread or one with
  nothing to unlink. `parent` is the thread it was linked to, or `None` if it had only a lineage.
  An exception undoes the change, and the thread keeps its attachment files. For rows that only
  have to go with the thread, a foreign key with `on_delete=CASCADE` is enough. See [Changing your
  own rows with a
  thread](https://artui.github.io/django-spec-agents/storage/#changing-your-own-rows-with-a-thread).
- **`SpecToolset.call_arguments()`: what the call in progress was sent.** Read it in `call_seeds`,
  `translate_exception` and every other method a call goes through, or in an `exception_map`
  handler; no signature changed. It holds what the caller sent, never a value the server binds, and
  is `None` while the tools are listed. See [What the call was
  sent](https://artui.github.io/django-spec-agents/spec-tools/quickstart/#what-the-call-was-sent).
- **`SpecToolset.around_call(*, ctx, tool_name)`: hold a transaction, a `SET LOCAL` or a tenant
  schema around a call.** Override it to return a context manager; the whole call runs inside it,
  in the thread that runs the call, and the default holds nothing. It sees the exception as it was
  raised, so a transaction rolls back even where `translate_exception` or `exception_map` turns the
  error into an answer. A project that overrides the private `_call_spec` for this can stop. See [A
  transaction or a tenant around the
  call](https://artui.github.io/django-spec-agents/spec-tools/quickstart/#a-transaction-or-a-tenant-around-the-call).
- **`AgentConventions(opening=...)` changes the first line of the instructions alone**, and `None`
  drops it. The default instructions have not changed, and neither has a `base` you wrote yourself.
  The default `base` now starts with `{opening}`: if you build yours by editing the text of
  `AgentConventions().base`, a replacement of its first sentence no longer finds it, so pass
  `opening=` instead. See [Changing what the model is
  told](https://artui.github.io/django-spec-agents/spec-tools/quickstart/#changing-what-the-model-is-told).
- **The quickstart shows how to refuse a call before a person is asked to approve it**, with a
  tool's `args_validator_func`. It is a recipe to copy, and works with `ToolGuard` as it is. See [A
  check before the person is
  asked](https://artui.github.io/django-spec-agents/spec-tools/quickstart/#a-check-before-the-person-is-asked).

### Changed

- **The schemas of `create_routine` and `update_routine` name the weekdays.** The items of
  `schedule.weekdays` are now `oneOf` a number and its day, `0` and "Monday", in the language active
  when `authoring_toolset` is called. What a call may send, and the text that refuses a bad weekday,
  are as before.
- **The tool catalog describes the fields of a union of objects**, which it skipped before. A field
  that two of the objects describe differently is still left out.

### Fixed

- **`max_result_bytes` now covers the message of a call the server refuses.** A result with
  `isError` set was never measured, so a connector's server could put a message of any length
  into the model's context and the audit record. A message over the ceiling is now left out: the
  call still fails, and the model reads that the server refused it and that its message was over
  the ceiling. It raises `ConnectorLimitError` with `limit="max_result_bytes"`, so code that
  words a limit for the person words this one too. A shorter refusal reads as before. The
  message of a protocol-level rejection is held to the ceiling too, and stays a `ModelRetry`. See
  [Bounds](https://artui.github.io/django-spec-agents/connectors/#bounds).
- **Pruning run logs no longer strands a thread that is waiting on an answer.** `prune()` and
  `agent_store_prune_run_logs`, `--dry-run` included, deleted the logs of a waiting thread once they
  passed the window, so a transport that proves an approval from the log could no longer accept one.
  Every run log of a waiting thread is now kept, and of a thread whose live claim replaced a wait.
  The cost: a thread nobody answers keeps its logs until its conversation is deleted. See
  [Run status and event logs](https://artui.github.io/django-spec-agents/storage/#run-status-and-event-logs).
- **Deleting a conversation ends its thread's wait.** `DefaultConversationStore.delete` left a
  `DefaultRunStore` thread `waiting`, so a call it held could still be approved after the
  conversation was gone. The thread is now `idle`, its logs are pruned by age, and
  `claim(..., resumes=...)` for the held run raises `RunNotParkedError`. The wait stays while the
  owner has another conversation with that thread id in any scope. See [Run status and event
  logs](https://artui.github.io/django-spec-agents/storage/#run-status-and-event-logs).
- **Deleting a thread inside your own transaction no longer loses its files when that transaction
  is rolled back.** `DefaultConversationStore` removed the attachments nothing else refers to at
  once, so a rollback brought the thread back without its files. They now go when the outermost
  transaction commits, and a delete outside any transaction still removes them before it returns.
  A test that runs in a transaction, as Django's `TestCase` does, sees them go only under
  `captureOnCommitCallbacks(execute=True)`.
- **With a read replica, unused attachments are found on the database they are deleted from.** The
  rows were locked there, but whether anything still referred to them was read from the replica, so
  one that lagged could cost a thread a file it had just gained.

## [0.73.0] — 2026-12-28

### Added

- **A connector policy can say why a connector a person sees may not be used. Opt in: add
  `unavailable_reason` to your policy.** `unavailable_reason(request, connector)` returns your own
  text, such as "This service hasn't been approved", or `None`. A connector with a reason is left
  out of runs, and a call to it in a run already going is refused. The text is for your list of
  connectors, read with the new `connector_unavailable_reason(policy, request, connector)`: neither
  the model nor a view is told it. `connector_view_toolset` takes `policy=` and `request=`, both
  optional, and with them refuses such a connector's views. `ConnectorPolicy` does not require the
  method, so a policy without it works unchanged. django-ag-ui wraps your policy and, as of 0.134.0,
  does not pass the method on, so it has no effect there until a django-ag-ui release does. See [A
  connector that may not be
  used](https://artui.github.io/django-spec-agents/connectors/#a-connector-that-may-not-be-used).
- **A host can tell its own connector limits from what the server said.** A model's connector call
  past `call_timeout` or `max_result_bytes` now raises `ConnectorLimitError`, a `ToolFailed` whose
  `limit` names the `ConnectorLimits` field. Read it in a capability's `wrap_tool_execute`, as the
  `__cause__` of pydantic-ai's `ToolFailedError`, and show the person words of your own. What the
  model reads has not changed. The audit record has not either, except for a call from a code-mode
  sandbox: its `error` starts with `ConnectorLimitError:` where it was `ToolFailed:`, so check any
  alert that matches that text. See
  [Bounds](https://artui.github.io/django-spec-agents/connectors/#bounds).

## [0.72.0] — 2026-12-28

### Added

- **A system check, `django_spec_agents.E010`**, fails for an installed connector model when the
  `[connectors]` extra cannot be imported, and its hint is the pip command. Without the extra
  every run for someone who sees an enabled connector failed with an `ImportError`, and nothing
  said so before. It runs with `"django_spec_agents"` in `INSTALLED_APPS`, and imports nothing
  of the extra in a project with no connector model. A server that skips system checks still
  fails in the run, so run `manage.py check` when you deploy.
- **A policy can skip one firing of a routine without turning it off.** `can_run` returning `False`
  pauses the routine until a person turns it on again. For a temporary no, such as a spent budget or
  a maintenance window, raise the new `RoutineFiringSkippedError(reason)` from `can_run` instead:
  the routine stays enabled, `next_fire_at` moves to the next firing, and the reason is logged. A
  skip the worker meets, after the sweep enqueued the firing, does not pause the routine either.
  The error is a `RoutineFiringRefusedError`, so django-ag-ui's "run now" already answers with the
  reason. `SweepResult` has a new list, `skipped`, and `run_due_routines` ends each line with its
  count, so check any code that parses that line. `False` still pauses. See [A temporary
  no](https://artui.github.io/django-spec-agents/routines/#a-temporary-no).
- **The Connectors page shows how to mark what a connector's server wrote.** A capability of your
  own puts a note on each connector tool's description and result, so the model can tell the
  server's text from yours. It is a recipe to copy, not an option of the package, and it is not a
  security boundary: the approval on every call still is. It tells connector tools apart by
  `CONNECTOR_METADATA_KEY`, from `django_spec_agents.types.connector_metadata_key`. See [Marking
  what the server
  wrote](https://artui.github.io/django-spec-agents/connectors/#marking-what-the-server-wrote).
- **A connector policy can answer the check before each call itself. Opt in: add `recheck_call` to
  your policy.** `recheck_call(request, connector, tool_name)` returns a `ConnectorCallAnswer`: `GO`,
  `ASK` or `REFUSE`. It is asked in place of `visible`, `can_write` and `can_always_allow`, so it can
  save queries or refuse for a reason of your own. It cannot turn a connector back on, or bring back
  an always-allow a person took back. `ConnectorPolicy` does not require it, so a policy without the
  method works as before. See [What is checked again before each
  call](https://artui.github.io/django-spec-agents/connectors/#what-is-checked-again-before-each-call).

### Changed

- **A connector call its server refuses is now a failed call, not a retry.** When a server
  answers a call with `isError`, the model is told that the call failed, with the server's
  message, rather than asked to retry. It may still call again. The tool result's outcome is
  `failed` where it was `retried`, so a chat that draws outcomes shows the call as failed, not
  as done. The refusal no longer spends the tool's retry budget, so a server that refuses again
  and again does not end the run; bound a model that keeps calling with run-level `UsageLimits`.
  The audit records a failure as before, but `AuditEvent.error` now starts with
  `ToolFailedError:` instead of `ToolRetryError:`, so change any query that matches on it. A
  server that reports wrong arguments with `isError` is covered too. A call rejected at the
  protocol level, such as one to a tool the server no longer has, is still a retry, and
  `call_tool_for_view` still returns the `isError` result. See
  [Bounds](https://artui.github.io/django-spec-agents/connectors/#bounds).

### Security

- **Turning a connector off, signing out of it or taking back an always-allow during a run now
  stops the next call it covers from going through unasked.** A run read the connectors and the
  always-allowed tools once, when it was built, so it went on calling a server the person had turned
  off or signed out of, and went on without asking after they took back "always allow". Each call now
  checks again first. It is refused, and nothing is sent to the server, when the connector was turned
  off or removed, when `policy.visible` no longer lists it, or when the store no longer holds the
  credential the run connected with. It asks when the always-allow no longer stands. A call the
  person has just approved is not asked about again. The check costs each connector call a few
  queries and one `CredentialStore.get`, and a check that raises refuses the call. The tools you
  allowed and approved are still read once per run, so one you remove during a run stays callable:
  turn the connector off to stop it now. There is nothing to change in your code, unless your policy
  wraps another one: pass `recheck_call` on, and know that a wrapper answering `visible` from rows it
  read once still calls a connector the wrapped policy now hides until the run ends. django-ag-ui
  wraps your policy this way today: it answers `visible` from rows read once and does not pass
  `recheck_call` on. So under django-ag-ui a newly hidden connector is still called until the run
  ends and your `recheck_call` is not asked, until a django-ag-ui release changes that.

## [0.71.0] — 2026-12-28

### Added

- **A queue can say how a finished firing ended. Opt in: add `outcome` to your queue.** `FiringState`
  says only `finished` for a routine's firing that completed, failed, was cancelled, timed out or
  waits for an answer. The new `OutcomeFiringQueue` protocol is `FiringQueue` with
  `outcome(run_id) -> RunOutcome | None`, which tells them apart. `FiringQueue` does not change, so
  a queue without the method works as before. Copy the method from [Queuing a headless
  run](https://artui.github.io/django-spec-agents/spec-tools/background-runs/#queuing-a-headless-run).
- **A parked call can say which connector it goes to.** `RunWaiting` has an optional `connector`,
  `None` by default, and `build_run_waiting` takes it as `connector=`: a `WaitingConnector` with the
  connector's `id`, `name`, `host`, `editable`, `shared_credential` and `can_always_allow`.
  `DefaultRunStore` keeps it, so an approval shown after a reload, or for a routine or a child
  session, can name the server. It is as it was when the run stopped, so check a permission in it
  again before acting on it. It needs no migration, and a call stored by an older version loads with
  `None`. The calls in `waiting` have the `connector` key too, `null` without one, where
  `run_headless`, `run_agent_spec` and `run_work_item` present their stop and where the agent's
  `list_tasks` and `check_task` tools show a child session.

  **Deploy this version to every process that reads the run store before any of them passes
  `connector=`.** In 0.70.0 and older, `get` and `get_many` raise `TypeError` when they read a
  thread parked with a connector, and `get_many` then returns none of the threads asked for. The
  same happens if you go back to 0.70.0 while such a thread is parked. Upgrading this package alone
  is safe in any order: a call without a connector is stored exactly as before. From this version
  on, `DefaultRunStore` ignores a key it does not know in a stored call and its connector. See
  [Run status and event logs](https://artui.github.io/django-spec-agents/storage/#run-status-and-event-logs).
- **The audit says who the user was, and whether a person approved the call.** `AuditEvent` has two
  new fields, and an `AuditLogger` you wrote for an earlier release works as before. `user_id` is the
  primary key of the run's user as text, `None` for an anonymous one. An impersonated run has the
  actor there and the subject in `impersonated`. `clearance` is a `CallClearance`: `approved`,
  `always_allowed` for a connector's tool the person always allows, or `not_needed`. A person gave
  the approval when `answered_by` is `None`, and a grant, the reviewer or your code gave it when
  `answered_by` names one. `LoggingAuditLogger` writes both, as `user=` and `clearance=` before
  `answered_by=`, so check any code that parses its lines. `ConnectorToolset.call_tool_for_view`
  takes the `user` to record. See [What lands in a
  record](https://artui.github.io/django-spec-agents/policy/#what-lands-in-a-record).

### Changed

- **`update_widget` is left to the person.** It joins `NEVER_AUTO_APPROVED`, for django-ag-ui's
  tool that replaces a saved widget for good. A tool of your own called `update_widget` is no longer
  answered by a grant, by a name list or by `"all"`, in `GrantedApprovals` or `ReviewedApprovals`:
  a person is asked. To have it answered in the run again, give it another name.

### Fixed

- **A widget replays a tool that keeps a value of its own under the connector metadata key.** If that
  value was not a dict, `replay_tool_call` raised after the tool had run, with no audit event.

### Security

- **"Always allow" stops applying when a tool approved as read-only is no longer said to be.** The
  approved snapshot did not record the server's `readOnlyHint`, so a tool that a person always
  allowed as one that only reads kept running unasked after its server marked it as one that writes.
  `snapshot_tool` now records the hint as `ApprovedTool.read_only`, and a missing one as `False`. If
  the approval says `True` and the server's listing no longer does, the tool stays offered and asks
  on every call. A hint that appears later removes no question. An approval stored before this
  release has no such record, so its always-allow applies as before. **The host has to store the
  hint for this to protect anyone**: store what `snapshot_tool` returns, or set `read_only` where
  your code builds an `ApprovedTool`, then have the tool approved again. django-ag-ui's connector
  editor, as of 0.134.0, stores it for a tool saved after a test (with web component 0.23.0 or
  later). Its **Always allow** on an approval card does not: that save drops the hint from every
  tool of the connector, which is then unprotected until the connector is tested and saved again.
  No migration is needed, and `tool_schema_hash` is unchanged, so no approved tool reads as
  changed. See
  [Approval on every call](https://artui.github.io/django-spec-agents/connectors/#approval-on-every-call).

## [0.70.0] — 2026-12-26

### Added

- **A run can give back an approval it settled, if the approved call never started.**
  `DefaultStepStore` and the `ApprovalClaiming` protocol have `reopen_approval`. A run that is
  stopped while it settles an approval never runs the call, and until now no run could claim that
  approval again. Only the run that holds the approval can reopen it, and it need not wait for the
  settling write to end. Call it only for an approved call that never started, or the call can run
  twice, and never for a denial, or the denied call can be approved. `release_approval` still
  answers `False` on a settled approval. A step store of your own with only the three methods of
  0.69.0 works as before, but it no longer passes `isinstance(store, ApprovalClaiming)`, and a type
  checker refuses it as one. So check `callable(getattr(store, "reopen_approval", None))` before you
  call it. See [One run answers an
  approval](https://artui.github.io/django-spec-agents/storage/#one-run-answers-an-approval).

## [0.69.0] — 2026-12-25

### Added

- **A step store can hand an approval of a call to one run only.** `DefaultStepStore` has
  `claim_approval`, `release_approval` and `settle_approval`, the new optional protocol
  `ApprovalClaiming`, so a transport can keep two approvals sent at the same moment from running the
  call twice. A claim lapses after the lease it was given; a settled one never does. It needs no
  migration: claims are rows of the tool effects table, so a query of your own on `StoredToolEffect`
  now also finds rows whose `status` is `approval_claimed` or `approval_settled`. See
  [One run answers an approval](https://artui.github.io/django-spec-agents/storage/#one-run-answers-an-approval).

### Fixed

- **A parent is no longer told twice that its work item was refused as its run began.** When a link
  of the chain lost access after the worker's checks, `act_as_stored_chain` told the parent thread
  while the item was still `running`, and the job then waited for the parent's reply. A
  `settle_stranded_work` past the limit in that time settled the item and told the parent again, so
  the parent agent answered twice. `run_work_item` now records the item as `failed` before that
  report, as it does for a run that ended. An item that was already settled, or `cancelled`, sends no
  report of the refusal. The item's `reason` names the kind of error also when the runner returns the
  failure instead of raising it. No signature changes. A report lost after the record, as when the
  worker is killed between the two, is not sent again: the item says how it ended. See
  [When an item's end is recorded](https://artui.github.io/django-spec-agents/work-items/#when-an-items-end-is-recorded).

## [0.68.0] — 2026-12-25

### Added

- **A stored skill can be shared and taken back.** `change_skill_scope(policy, request, skill, scope)`
  moves a skill between `personal` and `shared`, and keeps its id, text, flags, `enabled` and
  `created_by`. It needs a policy with two methods, `scope` and `place`, the new optional protocol
  `SkillPlacing`, because the scope is held in your own columns. With them, `create_skill` takes a
  `scope`, and so does the agent's `create_skill` tool. No tool moves a stored skill. See
  [Sharing a skill and taking it back](https://artui.github.io/django-spec-agents/skills/#sharing-a-skill-and-taking-it-back).
- **A skill name that is taken is refused with the reason.** A policy with `name_taken`, the new
  optional protocol `SkillNaming`, is asked by a create, a rename and a change of scope. A taken name
  raises `InvalidSkillError` with field `name`, also when only your database constraint catches it.

### Changed

- **A refused skill write no longer names the skill.** `SkillWriteRefusedError` reads "This skill may
  not be written by this caller.", because the row read under the lock can have a new name that the
  caller may not see.
- **Breaking: `update_skill`, `disable_skill` and `enable_skill` no longer change the instance you
  pass.** They read its row again under a lock, write that, and return it. Use the returned skill, or
  call `refresh_from_db()` on yours. A deleted row now raises the model's `DoesNotExist`.
- **Breaking: a saved connector refuses a change of `url` or `shared_credential`.**
  `AbstractConnector.save()` raises a `ValidationError` for either, and `clean()` reports it on the
  field, so a Django admin form, a script or an `update_or_create` that changed one through `save()`
  now fails. Members' stored credentials and approved tools went to the new server with the row, and
  a credential could be stored as everyone's when the flag changed during a sign-in. Remove the
  connector and add it again, or move it with a queryset update and revoke and clear what belonged to
  the old server. A save whose `update_fields` names neither field is never refused, and `clean()` no
  longer refuses an unchanged URL that the URL policy has since come to refuse, as `save()` did not.
  See
  [Moving a connector to another URL](https://artui.github.io/django-spec-agents/connectors/#moving-a-connector-to-another-url).

### Fixed

- **An update, a disable or an enable no longer undoes what was written since its skill was read.**
  Each saved the whole row from the instance it was given. One read before the skill changed owner
  wrote the old owner back, and one read before a delete inserted the skill again.
- **Signing out of a connector while its token refreshes is no longer undone.**
  `connector_credential` refreshed a due `TokenPair` over the network and then saved it whatever had
  happened meanwhile, so a sign-out or a deleted connector got its credential back, and a new sign-in
  was overwritten by the old one refreshed. It now asks the store again first. A credential that is
  gone stays gone and the answer is `None`; one that was replaced is kept and used. So a refresh calls
  `CredentialStore.get` twice, and the protocol is unchanged. A change that lands between that second
  look and `save` can still be overwritten, and the pair that is dropped is not revoked upstream. See
  [what is left to the store](https://artui.github.io/django-spec-agents/connectors/#a-token-pair-refreshes-itself).

## [0.67.0] — 2026-12-25

### Added

- **The receipt of a delegated task says which agent got it.** `ChildSessionReceipt` has a `handle`,
  which `delegate_to` fills with the handle it ran with. When a person changed the handle while
  approving the call, the stored call kept the proposed one and nothing else in the thread's messages
  held the other, so a client that reloaded the thread showed the wrong agent. The work item always
  had the right one. `start_session` leaves it `None`, and a receipt stored before this release has
  no such key. See
  [From a chat](https://artui.github.io/django-spec-agents/work-items/#from-a-chat).

## [0.66.0] — 2026-12-24

### Added

- **`WakingInboundQueue.wake(thread, *, request)`** wakes a thread that is idle and holds messages,
  as each `enqueue` does, without adding one.

### Fixed

- **Work that succeeded is no longer marked failed while its job waits for a reply.** `run_work_item`
  recorded an item's end only once the runner returned, and from 0.124.0 django-ag-ui's runner also
  waits there for the replies its run started. An item whose own run was over stayed `running`
  through a slow reply. Past `timeout` plus a minute, `settle_stranded_work` or a second delivery then
  marked it `failed` and told its parent so. The end is now recorded when the item's own run stops,
  before its parent is told, whether it completed, parked, failed, timed out or was cancelled. What
  the runner returns or raises at last still replaces it, unless the item was changed since. A larger
  `timeout` that you gave `settle_stranded_work` because of this can go back to the one
  `run_work_item` has. See
  [when an item's end is recorded](https://artui.github.io/django-spec-agents/work-items/#when-an-items-end-is-recorded).
- **The reply to refused work is no longer cut off.** The report of an item that the worker refused,
  or whose checks raised, wakes the parent thread outside any run, and so does the report of an item
  settled as stranded. That reply was cancelled when the worker's event loop closed behind it. With a
  `WakingInboundQueue` it now runs to its first stop before the job, or `settle_stranded_work`,
  returns, so either can take as long as the reply does. A runner whose `queued` attribute is true, as
  django-ag-ui's is when it is given a `queue`, enqueues the reply as before. There is nothing to turn
  on. A host that replaced the runner for such reports itself can stop doing so.

## [0.65.0] — 2026-12-24

### Security

- **A named agent's run is no longer offered the tools that write a skill.** `SkillPolicy.can_write`
  is asked about the person on the request, never about the agent. So an agent working for an
  organisation admin could write a company-wide skill that it may not write itself, once the admin
  approved the card, or at once with the tool guard off. In a run whose `ctx.deps.chain`, or whose
  principal's own, is not empty, `StoredSkills(authoring=True)` and `build_skill_tools` now offer `list_skills` and none of
  `create_skill`, `update_skill`, `disable_skill` and `enable_skill`, and the bundled `create-skill`
  skill is left out. The stored skills are offered as before, and a run with no named agent keeps
  every tool. There is nothing to turn on, and a filter of your own that hid these four tools from a
  named agent can go. A write that was waiting for approval in such a run when you upgrade is not
  made: the model is told the tool is unknown. See
  [offering stored skills](https://artui.github.io/django-spec-agents/skills/#offering-stored-skills-to-the-agent).

## [0.64.0] — 2026-12-24

### Fixed

- **A stand-in request around another stand-in is still recognised as a request.** A call made for a
  named agent, or for a lone `principal`, hands a spec's checks and service a stand-in for the run's
  request, which answers `user` and `auser()` with whom the call acts as. When the run's own request
  was already such a stand-in, `isinstance` did not see the request inside. django-spec-rest's
  `DRFPermissionCheck` could then write the person it was asking about onto a live DRF request, and
  handed permission classes a Django request without DRF's attributes. This is hardening: no path in
  the package that nests them was found. Your own code would nest them by passing the `request` a
  service receives into another run's `call_context` beside a `principal`. If you do, use
  django-spec-rest 0.25.0, which the full effect needs: 0.24.0 overwrites the live request even under
  a single stand-in, and now does so for a nested Django request too.

## [0.63.0] — 2026-12-24

### Added

- **A host can look conversations up by id and by title without listing them all.**
  `SearchableConversationStore`, an optional protocol beside `ConversationStore`, adds
  `list_by_ids(thread_ids, *, request)` and
  `list_by_title(text, *, request, limit, thread_id_prefix="")`. Both answer the owner's own
  `ConversationMeta` rows, the newest first, and `DefaultConversationStore` runs one query for
  each. `ScopedConversationStore` offers them only over a store that has both, and there the limit
  counts this scope's threads alone. There is nothing to turn on and no migration: a host that uses
  `DefaultConversationStore` calls them when it wants them. `ConversationStore` is unchanged, so a
  custom store keeps working without them; a `ModelConversationStore` subclass opts in by defining
  the `_list_by_ids` and `_list_by_title` hooks. A subclass of `DefaultConversationStore` that
  narrows `_list` inherits both reads without its narrowing, so narrow their two hooks as well. See
  [finding threads by id or by title](https://artui.github.io/django-spec-agents/storage/#finding-threads-by-id-or-by-title).

### Fixed

- **A message to a deleted child's thread no longer starts a run with every tool of the mount.** A
  child runs with its parent's tools only, and those bounds are stored with its conversation. Once
  the conversation was deleted, a message or an answer still woke the thread, and the run had no
  bounds. `wake_thread`, given `conversations`, now starts nothing for a thread that store holds no
  conversation for, and the message stays queued; answers to a deleted child's questions are not
  acked. `WakingInboundQueue` does the same for the agents named in its `conversations`. The threads
  no longer woken are a deleted one, one that never ran, one whose first run failed before its
  conversation was saved, and one queued as a work item, since nothing stored tells them apart. A
  call with no `conversations` is unchanged, so name every agent whose mount keeps conversations. If
  you pass a `NullConversationStore`, which holds nothing, leave it out to keep waking its threads.
  See [waking a thread](https://artui.github.io/django-spec-agents/child-sessions/#waking-a-thread).
- **A store subclass's own `unlink_parent` or `check_identifiers` is called.**
  `ModelConversationStore` set its `unlink_parent`, and `ScopedConversationStore` both methods, over
  one a subclass defined, which was then never called. The subclass's method is now kept, as it is
  for the new `list_by_ids` and `list_by_title`.
- **Five exceptions can be pickled and copied**: `RecipeError`, `ConnectorNotConnectedError`,
  `WorkRefusedError`, `RunIdReusedError` and `RunNotParkedError`. Pickling one, as on the way
  between processes, or copying it raised an error about its constructor, or about a `str` with no
  `name`, in place of the error itself. The copy now has the same type, message and attributes.

## [0.62.0] — 2026-12-23

### Fixed

- **The note beside a spec tool's attached file names a tool the model can call.** With the
  `SpecToolset` inside a toolset that prefixes or renames tools, the note said to call the tool by
  the name it has inside, which the model does not have, and so did the text that replaces the note
  once the file is gone. It now has the name the model called. A call that is not in the run's
  messages, such as one made by code under `CodeMode`, gets a note that names no tool: a selector's
  says to "repeat the call that returned it, with the same arguments", and a service's that "making
  the call that returned it again repeats what it does". A tool the model calls with no prefix keeps
  its note. Stored notes are still recognised, and one written under a prefix is replaced by text
  with the prefixed name. The note counts against `max_result_bytes`, so with a longer name a file
  close under that ceiling can now be described instead of attached. See
  [files from a spec tool](https://artui.github.io/django-spec-agents/spec-tools/quickstart/#a-file-result).

## [0.61.0] — 2026-12-23

### Added

- **A host can word the approval card of the routine tools.** `authoring_toolset` takes
  `card_text=`, a function that gets a `RoutineCard` (the operation, the routine, the cleaned draft,
  the pinned grant and the default text) and returns what the person reads before a create, an
  update or a pause, so a card can be translated or added to. The card is what they consent to: see
  [what it must still tell them](https://artui.github.io/django-spec-agents/routines/#wording-the-card).
  A function that raises or returns no text fails the call, asks nobody and writes nothing. Without
  it the text is unchanged.
- **`InvalidWidgetError.code` says which rule refused a widget's scope**: `frozen_path`,
  `unavailable_button` or `no_viewer`, and `None` for every other refusal. The message can name a
  key of the data and the code cannot, so a client can word the refusal itself. The messages are
  unchanged. See
  [why a scope was refused](https://artui.github.io/django-spec-agents/widgets/#why-a-scope-was-refused).

### Fixed

- **A named agent saved with a generator as `update_fields` is written.** `save()` used it up while
  looking for `enabled`, so fields were left out with no error.
- **A widget refreshes, takes a click and is saved where a capability keeps state on the run**, as
  `ToolGuardrail` of pydantic-ai-harness does from 0.83. With pydantic-ai 2.83 or later each refresh
  and click ended `failed`, with "requires capability state" in the log, and a save bound no tool.
  The state is fresh for each call, so a budget does not count across refreshes. `ToolGuardrail`'s
  `guard` holds on a refresh and a click; its `result_guard` does not run there. See
  [the hooks of a capability](https://artui.github.io/django-spec-agents/widgets/#the-hooks-of-a-capability).
- **An `InvalidWidgetError` can be pickled and copied.** Rebuilding one raised a `TypeError` about
  its missing `field`.
- **A pause is not lost when its named agent is saved at the same moment.** `save()` read the row
  and wrote it with nothing between them held, so a pause that landed there was overwritten and the
  agent ran on. It now locks the row until its transaction ends; on SQLite it holds the database for
  writing. A `post_save` receiver therefore runs before the commit: queue a task from it with
  `transaction.on_commit`. The lock does not block inserting a row that points at the agent. A save
  of `enabled` or `paused_reason` with `update_fields` now also writes `updated_at`.
- **An enable that was rolled back can be done again.** Saving the same instance once more left the
  agent disabled, with no error. A disable that was rolled back no longer lets `enabled = True` undo
  a later pause. If the agent was saved in any other way since the rollback, read the whole row again
  first.
- **A named agent read before it was paused keeps `paused_reason` when it is saved disabled.** The
  save cleared it, and so did one whose `update_fields` names `paused_reason`. A reason you change on
  an agent you read as disabled is still written. See
  [When its sponsor is lost](https://artui.github.io/django-spec-agents/named-agents/#when-its-sponsor-is-lost).
- **A work item whose run failed says why.** It ended `failed` with an empty `reason`. It now names
  the kind of failure, such as a server without the extra a duty needs, and never the error's text.
  An error while writing it no longer hides the run's own. `list_tasks` still drops such an item once
  its conversation is deleted: it lists a failed item from its row alone only when its checks broke
  or its worker was lost, so not one your own code failed with another `reason`. See [When a run
  fails](https://artui.github.io/django-spec-agents/work-items/#when-a-run-fails).
- **`paused_reason` no longer holds the text of an error that failed a named agent's own work.** That
  text can hold data or a secret. It now has the error's class, such as `ValueError`; a limit or a
  loop is still described. An agent paused before you upgrade keeps the text it has. See
  [what disables it](https://artui.github.io/django-spec-agents/named-agents/#what-disables-it).

## [0.60.0] — 2026-12-23

### Added

- **A named agent can use the `[mcp]` bridge.** `MCPToolset` calls as `ctx.deps.principal` where
  the run has one, so django-spec-mcp asks a spec's permissions of the agent and of the person, for
  the listing and for the call. It offered such a run no tool before. Set
  `SPEC_MCP["FILTER_LISTINGS_BY_PERMISSIONS"]` to leave out of the listing what either may not use.
- **An impersonated run can use the `[mcp]` bridge**, as the subject, where
  `SERVICE_SPECS_IMPERSONATION_POLICY` agrees. Its results carry no MCP App view. See
  [Impersonated runs](https://artui.github.io/django-spec-agents/impersonation/).
- **`AuditEvent.impersonated` names whom an impersonated run is logged in as**, as a
  `(kind, identifier)` pair such as `("user", "42")`, and `LoggingAuditLogger` writes it as
  `impersonated=user:42`. It is `None` for any other run, a named agent's included, whose log line
  is unchanged. A sink that stores its own columns needs one for it. See [what the audit
  records](https://artui.github.io/django-spec-agents/impersonation/#what-the-audit-records).
- **The model is told when a file a tool read earlier is no longer attached.** A run over posted
  or stored messages can have the note a tool left beside a file and not the file. The model now
  reads "[name] is no longer attached." in place of that note, and how to get the file back:
  `read_attachment` with the id, a selector's tool with the same arguments, and for a service to
  say so, since calling it again repeats what it does. Notes stored before 0.59.0 are covered. Only
  the model's copy changes, and a request that still has the file keeps its note. `build_agent`
  composes the new `DetachedFileNotes` capability, so a host that uses it has nothing to do; add
  it to an `Agent` you construct yourself. See
  [the `read_attachment` tool](https://artui.github.io/django-spec-agents/storage/#the-read_attachment-tool).
- **A routine may run as a named agent.** Set `actor` to its handle, and return your agents' model
  from the new `named_agent_model()`. With a `requester` each firing runs as the chain of both;
  with none it is a standing duty, the agent alone within its charter. An agent that is missing,
  disabled or refused pauses the routine, which never falls back to the person. See
  [a routine as a named agent](https://artui.github.io/django-spec-agents/routines/#a-routine-as-a-named-agent).
- **`authorize_firing(policy, routine)`**, which looks the chain up and returns the user to enqueue
  the firing as, or raises `RoutineFiringRefusedError`, and **`may_write_routine(policy, request,
  routine)`**, which says who may write a routine. Use them where you called `can_run` and
  `can_write` yourself.

### Changed

- **The `[mcp]` extra needs django-spec-mcp 0.25.0**, up from 0.23.0: the first that takes more than
  one person as a call's user.
- **The result of a tool that attached a file has `metadata`**, `{"attached_file": <the file's
  identifier>}`, where it had none. The model never sees it.
- **`AbstractRoutine.principal` is now `requester`, which may be empty, so a host with a routine
  model owes a migration, written by hand.** `makemigrations` would remove `principal` and lose
  whom each routine runs as. Copy the
  [rename from the docs](https://artui.github.io/django-spec-agents/routines/#upgrading-from-059),
  which keeps every value.
- **`RoutinePolicy.can_run(principal, routine)` is now `can_run(chain, routine)`.** `chain` holds
  the principals a firing runs as, the named agent first and the requester last. With no `actor` it
  is the requester alone. Read `requester` for `principal` in the rest of your policy too.
- **A routine with no requester is seen and edited by its agent's sponsor alone**, whatever your
  policy's `visible` and `can_write` answer, until the policy sets `decides_standing_duties = True`.
  `list_routines` now asks the policy's `new_routine` for the model.
- **`build_tool_catalog` raises `PermissionDenied`** when the MCP server refuses the caller its
  listing, where it raised `RuntimeError`.
- **The docs no longer promise that audit is the last of the innermost capabilities.** pydantic-ai
  does not always keep their list order, so another innermost one can change what audit records.
  See [how to fix its place](https://artui.github.io/django-spec-agents/policy/#a-capability-that-sorts-after-audit).
- **Needs django-ag-ui 0.118.0** where you serve routines with it: earlier releases read
  `principal`.

## [0.59.0] — 2026-12-23

### Added

- **A named agent has a charter, and may do work of its own.** `enqueue_work` with an empty chain
  queues a standing duty, work no person asked for. It runs only the tools in the agent's
  `charter_tools`, and an empty charter permits nothing. Its sponsor owns the thread and answers
  its approvals, and specs ask their permission checks about the agent alone. It needs the
  `[harness]` extra. `WorkRefusedError` has a new code, `charter`. See
  [its charter](https://artui.github.io/django-spec-agents/named-agents/#its-charter).
- **A named agent can be held to an amount a run and a day**, with `charter_run_usd` and
  `charter_day_usd`, in every run of it. Return a store from the new `spend_store()` on your
  model first: an agent with an amount and no store is refused.
- **A runaway duty disables its agent**, with the cause in `paused_reason`: one that reaches an
  amount, one that loops, and `charter_max_failures` failures in a row. A duty's loop checks take
  their thresholds from `AgentConfig.loop_detection`; a run for a person has only the mount's own.
- **`disable_unsponsored_agents(model)`** disables each named agent whose sponsor may no longer
  answer for it.
- **`CharterGuard`**, the capability that enforces this. `build_agent` and `child_lineage_for`
  add it; add it to an `Agent` you construct yourself.

### Changed

- **`AbstractNamedAgent` has five new fields, so a host with a named agent model owes a
  migration**: run `makemigrations` and `migrate`. `AbstractWorkItem` has two, `started_at` and
  `cancel_requested_at`, so one with a work item model owes the same.
- **`run_due_routines` disables the named agents whose sponsor is lost** before it fires a
  routine. A host that installs no named agent model sees no change.
- **Enabling a disabled named agent needs a valid sponsor.** `save()` and `full_clean()` raise
  `ValidationError` without one, and `save()` clears `paused_reason` when it enables one. An
  instance read before the agent was disabled no longer enables it again when saved.
- **`enqueue_work` with an empty chain no longer raises `WorkRefusedError("chain")`.** It is
  a standing duty now, refused as `charter` until you give the agent one.

### Fixed

- **A work item whose worker was killed no longer stays `running` for good.** Schedule the new
  `settle_stranded_work(model, timeout=..., queue=...)`: an item past its limit becomes `failed`
  with a `reason`, and its parent thread is told once. Nothing runs again. See
  [when a worker dies](https://artui.github.io/django-spec-agents/work-items/#when-a-worker-dies).
- **A work item delivered twice no longer presents `cancelled` when nobody cancelled it.** The
  second delivery presents how the item ended, and settles one whose worker died. While the first
  run may be alive or waits for an answer, it raises `WorkRefusedError` with the new code `started`.
- **A work item that has ended keeps how it ended.** A run that finished late could overwrite
  `cancelled` with `done`.
- **`cancel_task` no longer reports a work item cancelled when its run could not be stopped.** It
  answers that it asked the session to stop and that it is still running, and the item stays
  `running`.
- **A child that failed before its conversation existed is listed as `failed`** by `list_tasks`,
  where it was missing.
- **The note beside an attached file no longer says the contents are attached "for this turn".**
  The stored tool result keeps the note after the bytes are gone, as in a run that continues
  after an approval or an answer, and a model could take it at its word and make up what the
  file held. It now reads that the contents were attached when the tool ran, that a later run
  may not have them, and what to do then: `read_attachment` says to call it again with the same
  id, a selector tool to call it again with the same arguments, and a service tool to say so
  instead of guessing, since calling it again repeats what it does. The `read_attachment`
  description says the same of runs rather than turns. Notes already stored keep the old text.
  The longer note counts against a spec tool's `max_result_bytes`, so a file close under that
  ceiling is now described rather than attached.

## [0.58.0] — 2026-12-22

### Added

- **Impersonated runs.** A run whose `AgentDeps.principal` is the kernel's `Impersonating` answers
  its spec tools as the subject, with the subject's permissions, once the project's
  `SERVICE_SPECS_IMPERSONATION_POLICY` and the spec's `allow_impersonation` admit it. The policy
  is asked on every call. The thread, memory and spend stay the actor's, so `AgentDeps` refuses an
  impersonation whose actor is not `user`, or beside a `chain`. Such a run connects no connector,
  offers no `delegate_to` and starts no child session, and `run_headless`, `run_agent_spec` and
  `run_work_item` refuse one. A refusal is a failed result the model reads. The audit record does
  not name the subject. See [impersonated
  runs](https://artui.github.io/django-spec-agents/impersonation/).

### Changed

- **`[specs]` and `[mcp]` need `django-service-specs>=0.50.0`.** It reserves the name
  `impersonator`. A spec's parameter, filter, context argument or registered seed of that name is
  refused, so rename it, and a service that declares it is handed the actor of an impersonated
  call, or `None`.
- **`ToolFailureConfig(reraise=(NotPermitted,))` ends the run on a refused impersonation**, and
  still not on a `PermissionCheckDenied` about the caller, which has to be named itself.

## [0.57.0] — 2026-12-22

### Changed

- **Some modules are now named for what they export.** Every old path still imports, but a test
  that patches a name a module looks up patches the new module: `agent.build_agent` (was
  `agent.agent_factory`), `agent.build_attachment_toolset` (`agent.attachment_toolset`),
  `integrations.mcp_toolset` (`integrations.mcp`), `registry.tool` (`registry.decorator`) and
  `check_configured_models` (`checks`). The models of `contrib.store` and `contrib.agent_users`
  are one per file under `models/`, imported from `models` as before. No migration is needed.

### Fixed

- **`build_tool_catalog` no longer asks every spec for its output on every call.** The `result`
  of a spec tool's entry resolved each spec's output up to three times per build, which a
  transport serving the catalog on each request paid every time. It is now worked out once per
  process, for as long as the spec (an MCP tool's binding) is alive, so a serializer whose
  `get_fields` depends on settings, the database or the language keeps its first result until
  restart. It is display only. Arguments, titles and choice labels are still built on every call.

## [0.56.0] — 2026-12-22

### Added

- **Work items: work queued for a named agent.** `AbstractWorkItem`, in the new
  `django_spec_agents.work_items`, is a row the host owns: the agent, the chain it acts through,
  the task, its state and its thread. `enqueue_work(model, agent, task, chain)` puts the agent in
  front of the chain and queues the item on a `FiringQueue` the host names, and the
  `run_work_item` spec runs it on a worker. The worker looks every link of the chain up again, so
  an agent disabled or a sponsor who left in between stops the item, and a chain with no person
  at its end is refused when it is queued and again when it is run. A check that raises leaves the
  item `failed` with a reason, never `running`, and tells the parent. A `dedupe_key` that names work
  through another chain is refused. The report comes back through
  the child sessions' inbound queue. System checks E008 and E009 refuse a model with no named
  agent model or no queue. `budget` is stored and not enforced. See [work
  items](https://artui.github.io/django-spec-agents/work-items/).
- **`WorkQueue.max_chain_length`**, 4 by default, is how many agents one piece of work may pass
  through. Work past it is refused with an answer the model can read, and nothing is queued.
- **`delegate_to(handle, task)`**, from `DelegationToolset`, hands work to a named agent the
  person mentioned. It is offered only when the new `AgentDeps.mentioned_agents`, which the
  transport fills, names someone. Work handed on from a child session keeps that child's gated tools
  and its bound.
- **A named agent can start child sessions.** `ChildSessionsToolset` takes `named_agents=`, which
  maps an agent id to the handle it starts, and `work_items=`. In a run with a chain the child is
  a work item with its own agent in front of the parent's chain. An id with no handle, or an agent
  that may not take the work, is refused. A child still queued counts against the limits, is
  listed as running and can be cancelled, up to its run's first step. It takes no message or answer
  until its thread has a conversation. Such a start's `ChildSessionReceipt.run_id` is `None`.
  A run with no chain starts its child as before.
- **`act_as_stored_chain(deps, conversation, agent_id=, queue=, principals=)`** returns deps that
  act as the chain a thread stores, with every link looked up again. A runner must call it on every
  run of every thread, before `agent.run`, and call `child_lineage_for` for a thread with no parent
  too. The latter then adds `ActingChain`, which refuses a run whose deps do not act as exactly that
  chain. A link that may no longer act refuses the run and sends the parent a `failed` report.
  `ChildLineageRecord` has a `chain`, and its `tools` may be `None`.
- **`DefaultConversationStore(agent_model=)`** lets every person in a thread's chain, and its
  agent's sponsor, open it, the sponsor while the agent still runs the store's `scope`. Lists and
  writes stay the owner's, and only the person the thread works for can run it. Off by default.

### Changed

- **`unlink_parent` keeps the lineage of a thread that acts through a chain**, so a parked run
  resumes as the agent and never as the person alone. A store of your own should do the same, and
  read the lineage from the database it writes, not from a replica.
- **`start_session` refuses a run whose deps have a `principal` and no `chain`**, as `principal`.
  It used to start the child as the user alone, without the principal.

## [0.55.0] — 2026-12-22

### Added

- **Named agents: a persistent agent that acts as itself.** `AbstractNamedAgent`, in the new
  `django_spec_agents.named_agents`, has a handle, the configuration it runs, an identity and a
  sponsor who answers for it. The host brings a `NamedAgentPolicy` and an
  `AgentIdentityResolver`, so no user model is assumed, and system checks E005 to E007 refuse a
  model without them or without a `sponsor`. `act_as_named_agent(deps, model, handle)` makes a
  run's deps the agent's: a spec then runs only where both the agent and the person it works for
  may run it. A disabled agent, or one whose sponsor or identity is gone, does not act.
  `named_agent_principals` resolves a queued chain back in a worker. `MCPToolset` cannot run as
  a principal: in such a run it offers no tool and a call raises `PermissionDenied`. A host whose
  memory resolver is `memory_namespace_for_user(ctx.deps.user)` must switch it to
  `memory_namespace_for_run(ctx.deps)` when it adds named agents, or an agent reads and writes
  the person's own memory. See [named
  agents](https://artui.github.io/django-spec-agents/named-agents/).
- **`AgentDeps.principal` and `AgentDeps.chain`**, empty in an ordinary run, which behaves as
  before. When `principal` is set `SpecToolset` runs specs as it, and `request.user` and
  `view.request.user` read as it too, so a check that reads either does not judge the person in
  the agent's place. A `chain` with no `principal`, or a principal with links and no `chain`,
  raises `ValueError`. Where `principal` is an `ActingFor`, a `get_user` of your own that answers
  with anything else raises `ImproperlyConfigured`.
- **`django_spec_agents.contrib.agent_users`**, an opt-in app whose `AgentUser` profile gives an
  agent a plain user to act as.
- **A connector says whose credential it connects with.** `AbstractConnector.credential_holder()`
  returns a `CredentialHolder`: the requester, the acting agent, or one shared by everyone. It
  follows `shared_credential` unless overridden, so no migration is needed. `credential_user` and
  `connector_credential` take `agent=`.
- **`AuditEvent.chain` names everyone a named agent's call acts for**, as `(kind, identifier)`
  pairs with the agent first, and `LoggingAuditLogger` writes it as `chain=agent:triage,user:7`.
  It is `None` for a run with no named agent, whose log line is unchanged.
- **`memory_namespace_for_agent` and `memory_namespace_for_run`** give a named agent a memory of
  its own.

### Changed

- **The kernel floor is django-service-specs 0.49.0**, in `[specs]` and `[mcp]`. `SpecToolset`
  now refuses a spec whose Validator has a top-level field named `request` or `view`, with
  `ImproperlyConfigured` when the toolset is built: a reserved name is never the model's to fill.
  Rename the field on the form, dataclass or serializer the Validator reads. A Validator that
  wants the run's own request reads it from its context's `call_context`.

### Fixed

- **The documented model ID is one the Claude API serves.** The README, the concepts page and
  `build_model`'s error now use `anthropic:claude-sonnet-5-6`. `anthropic:claude-sonnet-4.6` is
  not an Anthropic ID (theirs is hyphenated) and Pydantic-AI sends it as written;
  `anthropic:claude-sonnet-4-5` names a retired model.
- **A host with a read replica can save over, share and take back a widget read from it.**
  `save_widget`, `change_widget_scope` and the content check in `AbstractWidget.save()` now work
  on the database `router.db_for_write` names for the widget (or the one `save(using=...)`
  names), not the one the widget was read from. Before, `save_widget` and `change_widget_scope`
  asked the replica for the row lock, which a read-only replica refuses, and the row was judged
  as the replica held it: a change of scope could be answered as already made while the row
  stayed as it was, and a partial `save()` could accept content the stored row rules out. The
  returned row now comes from the write database.
- **`DefaultMemoryStore` escapes the tags pydantic-ai-harness 0.83 wraps memory in.** That release
  injects memory inside `<pyai:data kind="memory.snapshot">` instead of `<memory>`, and the store
  escaped only the `memory` tags, so a note holding `</pyai:data>` reached the model as written.
  Every write now escapes both, in any case and spacing and with any attributes, whichever harness
  is installed. A file already stored with such a tag is escaped by its next write; see [the
  wrapper and its tags](https://artui.github.io/django-spec-agents/storage/#the-wrapper-and-its-tags).
- **The docs name the error a spent retry budget records on each pydantic-ai.** From 2.82 it
  raises `ToolRetriesExceeded`, a subclass of `UnexpectedModelBehavior`, so the audit record of a
  tool that ran out of retries starts with `ToolRetriesExceeded:` where it started with
  `UnexpectedModelBehavior:`. The rest of the text is the same. A host that filters or alerts on
  the audit text should match both names; `ToolFailureConfig(reraise=...)` naming the base class
  works unchanged.

## [0.54.0] — 2026-12-21

### Added

- **The tool catalog describes nested arguments.** An `arguments` node of `build_tool_catalog`
  now carries `properties`, the same description of each of an object's fields, and `items`, that
  of a list's elements, so a client can label a nested value as it labels a top-level one. Before,
  only top-level arguments were described, and an object or a list of objects had no entry unless
  it had a title or a flag of its own. A list of plain values gains `items` too, when its elements
  have a format or labelled choices, as a multiple-choice filter's do. A `$ref`, one that leads to
  another included, and a nullable union are read through on the server, so no `$ref`, `$defs`,
  `type` or `required` is sent. A nested title is the field's own, never the referred model's.
  Fields are read to three levels, the arguments being the first, which is also where a model
  that refers to itself ends. A `@tool` with a pydantic model parameter needs
  `SchemaStrategy.PYDANTIC` for this: the hand-built schema states nothing about a model's fields.
  The `title`, `format`, `oneOf` and `x-hidden` a top-level argument already carried are
  unchanged, and one whose `$ref` leads to another, or to a nullable union, may gain a `format` or
  labels it was missing. See [argument
  display](https://artui.github.io/django-spec-agents/tools/#argument-display).

## [0.53.0] — 2026-12-18

### Changed

- **An MCP server's `permission_denied` result fails the call, and the run goes on.**
  django-spec-mcp 0.23.0 can answer a refusal after its `scopes` check as an `isError` result
  of type `permission_denied` instead of JSON-RPC `-32006`, when the server opts in with
  `SPEC_MCP["DENIALS_AS_TOOL_ERRORS"]` or `register_tool(denials_as_tool_errors=True)`.
  `MCPToolset` now names that type: it raises `ToolFailed` worded as `ToolFailurePolicy` words a
  denial of the caller in process, `The <tool> tool refused the call: <the refusal's message>`,
  so a refused spec reads the same to the model through `[mcp]` and `[specs]`. Before, the call
  also failed and the run went on, but the model read the bare message. `-32006` still raises
  `PermissionDenied` and ends the run. A `PermissionDenied` the service raises itself ends the
  run in process, and fails only the call over a server answering denials as results.
- **`SpecToolset` refuses a context argument named like a seed or a server-filled name through
  the kernel's `check_sources`.** The rule (a context argument named like a pool seed or a
  `tool_server_arguments` name is refused when the toolset is built) is the family's
  argument-source rule, now one kernel function every mount calls, so the refusal reads in the
  kernel's words, prefixed with the tool's name. What is refused is unchanged. A read, shape or
  `many_argument` named like a seed, `pool_seeds` registering `request` or `view`, and the
  toolset's own `page`, `limit`, `ordering` and `raw_values` stay the toolset's refusals: the
  kernel's `reserved` rule also covers Validator fields, which a seed's name leaves the model's to
  send here. A context argument named `transport` is now refused by the kernel's
  `ContextArguments`, as one named `action` is.
- **The `[mcp]` extra requires django-spec-mcp 0.23.0, and every kernel floor is 0.48.0.**
  django-spec-mcp 0.23.0 requires `django-service-specs>=0.47.0`, and `check_sources` is new in
  0.48.0, so `[mcp]`, `[specs]` and the dev group declare 0.48.0: one kernel floor across the
  package, which the lowest-declared-versions job tests. A `[specs]`-only install that held the
  kernel below 0.48.0 moves to it.

## [0.52.0] — 2026-12-17

### Added

- **A saved widget can be shared after it was saved, and taken back.** `change_widget_scope`
  changes only the scope of the saved row. The widget keeps its id, every viewer's pin,
  `saved_by`, `saved_at` and `version`. Before, sharing meant saving it again through
  `save_widget`, which made the sharer its saver, moved `saved_at` and raised the version, and a
  plain `save(update_fields=["scope"])` asked the policy nothing. Sharing asks `can_write` of the
  stored row and of the result, and `allows_shared_snapshot` of a snapshot. Taking it back asks
  `can_write` of the stored shared row alone. A `can_write` or snapshot refusal raises
  `WidgetWriteRefusedError`; a frozen path, a `keeps_viewer` that answers no, or a button that
  would answer `unavailable` once shared, because its fixed value is not in the tool's schema or
  the sharer's tools cannot reach the tool, raises `InvalidWidgetError` with field `scope` and
  says what it refuses. The message says that saving the widget again as shared, from the chat, may bind
  the button another way. It is async and takes the sharer's `toolsets` and `deps`, as
  `run_widget_action` does, and calls no tool. The row is locked while it is judged again and
  written, and the last of two requests wins. Asking for the scope the widget already has changes
  nothing and gives the same answer. A row deleted first raises the model's `DoesNotExist`. See
  [sharing it later](https://artui.github.io/django-spec-agents/widgets/#sharing-it-later-and-taking-it-back).
- **`WidgetPolicy.keeps_viewer`** says whether anyone would still see a widget once it is taken
  back. Return `False`, for example for a widget whose saver's account is gone, and taking it back
  is refused with field `scope` and a message to delete the widget instead. The default allows it.
- **The skill and routine tools can report a write.** `build_skill_tools`, `StoredSkills` and
  `authoring_toolset` take an optional `on_write: Callable[[Model], None]`, called with the saved
  row after each create, update, disable and enable of a skill and each approved create, update
  and pause of a routine. It runs in the thread and transaction of the write, so an `on_commit`
  it registers runs once the write commits; a refusal, a card waiting for approval, an edited
  approval, a missing name and a routine on another agent call nothing. It lets a host refresh
  a live view without a `post_save` receiver. Omitted, nothing changes.
- **A saved widget keeps the files it shows.** A widget outlives its conversation, but deleting
  the conversation used to delete a file the widget showed, leaving it a dead image.
  `DefaultAttachmentStore.keep_for_widget(widget, attachment_ids, request=request)` records the
  files a saved widget shows, and the store now counts them as references. **A saver must call it
  each time it saves a widget**, in the same transaction, with the ids of every attachment the
  widget shows (an empty list for none): each call replaces the last of the caller's own
  files, so a colleague saving a shared widget again leaves its first saver's files. An id is resolved only
  against the caller's own attachments; it returns the ids it recorded. Deleting a conversation,
  and `agent_store_prune_attachments`, keep a file a widget refers to. **A deleter must call
  `DefaultAttachmentStore.release_widget(widget)` before `widget.delete()`**, in the same
  transaction: it drops the widget's references and, once that commits, deletes the files nothing
  else refers to. Saving it again without a file does the same for that file. The store connects
  no signal, so a delete that skips `release_widget` (a queryset `delete()`, the admin, a cascade)
  leaves its references until `agent_store_prune_attachments` runs: the command now first releases
  the references of widgets whose row, or model, no longer exists. The store keeps the reference
  by the widget's `app_label.model_name:pk` of its concrete model, so a proxy names the same
  widget; it never names the host's widget model, and a host model needs no migration. The
  store's own migration `0015_widget_attachment` adds the table. A saver that does
  not call `keep_for_widget` keeps today's behaviour. See
  [Attachment lifecycle](https://artui.github.io/django-spec-agents/storage/#attachment-lifecycle).

## [0.51.0] — 2026-12-16

### Added

- **An agent can name the scope a spec reads from its view.** A spec written for HTTP may read
  `view.kwargs["id"]`, and an agent's call has no such view. A spec's `context_arguments` (the
  kernel's `ContextArguments`) are now asked of the model as arguments, and the view they build
  reaches the spec's checks, providers, selectors and service. Before, they were handed the run's
  own `view`, usually `None`. A required one left out comes back as a missing argument. A row
  `build` cannot find is told to the model as not found, and a denial it raises ends the run. A
  saved widget builds the context again on each refresh. The toolset refuses, when it is built, a
  context argument named like a pool seed, a name in that tool's `tool_server_arguments`, or a list
  tool's `page`, `limit` or `ordering`. A `view` returned by a `call_seeds` override still wins over
  the built one. The quickstart shows
  [the whole pattern](https://artui.github.io/django-spec-agents/spec-tools/quickstart/#a-scope-the-spec-reads-from-its-view).
- **An agent can ask a tool for raw values, so a saved widget adds and sorts correctly.** A
  formatter sends an amount as `$12,345.67` and a date as `01 Feb 2026`. A widget cannot add the
  first, and sorts the second in the wrong order with no error. A tool whose output has a formatter
  with `raw_on_request=True` (the kernel's `ValueFormatter`) now takes an optional `raw_values`.
  With `true`, the call returns those fields without formatting, and a live widget's refresh asks
  for the same. Each formatter opts in itself: a mask that did not still masks, a hidden field stays
  absent and a handle is unchanged. A value that is not a boolean is an argument error, and the
  service has not run. The output schema describes both calls. A tool with no such formatter keeps
  its schemas, and a call that does not ask gets the same payload as before. The toolset refuses,
  when it is built, a spec with a `raw_values` of its own on a tool that offers this one. The
  quickstart shows
  [the whole pattern](https://artui.github.io/django-spec-agents/spec-tools/quickstart/#raw-values-to-compute-from).
- **`SpecToolset.raw_values_requested()`** says whether the call in progress asked for raw values,
  for an override that adds a figure of its own, such as a formatted total in `shape_page`. If you
  override `render_output`, pass on the projection you were given: `None` gives the formatted one.
- **`AgentConventions.raw_values`** is the line of the instructions that says when to ask. It is
  said only when a tool offers the argument.

### Changed

- **The kernel floor is django-service-specs 0.45.0**, for the `[specs]` and `[mcp]` extras. Read
  its changelog for 0.44.0 and 0.45.0 before you upgrade.
- **The `[mcp]` floor is django-spec-mcp 0.22.0**, which takes context arguments and `raw_values`
  as `[specs]` does, so one spec takes the same arguments on both routes.
- **A thread that starts with a command is titled in words.** When the first message is one command
  and nothing else, such as `/weekly-recap`, the title is now `Weekly recap`. A message with more
  words is kept as written. `DefaultConversationStore` keeps the titles it has stored.
  `DjangoSessionConversationStore` works its titles out when it lists, so there an existing thread
  that starts with a command changes too.
- **The model that writes a widget's recipe is told how to compute amounts**: put `$number` around
  an amount sent as text, and never cut a number or a date out of formatted text. Such a path stays
  frozen.

### Fixed

- **A runner built late still marks the line that wakes a thread.** The server, the runner and the
  child-session tools need each other, so projects often wrap the runner in a small
  `__getattr__` proxy. Since Python 3.12 such a proxy failed the check for
  `accepts_prompt_metadata`, so the wake line was stored unmarked, with no error, and a frontend
  could not hide it. The attribute is now read from the runner itself. If that read raises
  anything but `AttributeError`, the wake fails with that error. The child sessions page shows how
  to build the server, the runner, the queue and the toolset together.
- **A child's or a routine's thread gets a real title.** Such a thread is saved before its run has a
  message, so `DefaultConversationStore` called it `New conversation` for good. It now takes its
  title from the first user message, at the first save that has one. Threads already stuck with
  that name are titled at their next save. A rename is kept, except a rename to exactly
  `New conversation`, which looks like a thread without a title.
- **A thread's preview is never raw tool data.** The preview took the latest message of any kind, so
  a thread ending in a tool call could show `{"items":[{}]}`. It now shows the latest text the user
  or the assistant wrote. A preview that `DefaultConversationStore` has stored is corrected at the
  thread's next save.
- **`DjangoSessionConversationStore` keeps a rename.** The next save of the thread used to drop it
  and bring back the derived title.
- **A store, skill policy or spec registry behind a `__getattr__` proxy keeps its optional
  methods.** These had the same fault as the runner above, also with no error.
  `ScopedConversationStore` did not offer `unlink_parent`. A skill policy's `reserved_names` was
  not applied and its `scanner` did not run, so a flagged draft was stored. `resolve_spec_mapping`
  returned the proxy, not its mapping. Each attribute is now read from the object itself. A method
  that is not callable is treated as missing; a `scanner` without a `scan` method still raises. If
  your own transport checks `isinstance` against `ResumableRunStore`, `WatchableRunStore` or
  `UnlinkableConversationStore`, read the method instead, as in
  `callable(getattr(store, "unlink_parent", None))`.

### Documentation

- **The quickstart says why a model may answer `2` where a person reads `Closed`.** Since kernel
  0.39.0 a tool sends a choice's stored value. Its label is only in the output schema, which is not
  sent unless you call `include_return_schemas()`.
  [A choice's label](https://artui.github.io/django-spec-agents/spec-tools/quickstart/#a-choices-label)
  shows one choice both ways, and a cheaper way for a project with few choices. The spec-tools
  page has a new "Raising the kernel" note that links to it.

## [0.50.1] — 2026-12-15

### Fixed

- **A saved widget's call always closes the toolset it opened.** If a capability's wrapper
  (`get_wrapper_toolset`) swapped the toolset for another one partway through a call, the call was
  refused or failed, but your toolset stayed open. An MCP toolset then kept its session. The same
  happened when a wrapper failed while the toolset was being opened, or failed to close. Your
  toolset is now closed once for each time it was opened, on a refresh, a click and a save. A
  toolset that fails to close, or whose close swallows errors, no longer hides a cancelled request,
  a timeout or the reason a call was refused.

## [0.50.0] — 2026-12-15

### Added

- **The cleanup command can also strip files a project asked to keep.** pydantic-ai's AG-UI adapter
  stores such a file (`preserve_file_data`) as an activity of type `pydantic_ai_file`.
  `agent_store_strip_inline_bytes` still leaves these alone, and now prints how many it left. With
  `--include-preserved` it removes their bytes. Each activity keeps its id and place, loses its
  `url`, and takes the type `django_spec_agents_stripped_file`, which the adapter skips, so the
  model no longer sees the file. The bytes cannot come back. django-ag-ui hosts get the switch that
  creates such files only in django-ag-ui 0.112.0, which is not released yet.
- **`strip_inline_binary_parts` takes `include_preserved`**, off by default, and
  `count_preserved_files` counts the files it would strip.

### Changed

- **A saved widget now follows the rules a capability adds by wrapping the agent's toolset**
  (`get_wrapper_toolset`), on a refresh, a click and a save. Before, only `prepare_tools` and
  `before_tool_execute` ran there, so a tool that a wrapper hides or holds in a chat still ran from
  a widget. If you pass no `capabilities`, nothing changes. django-ag-ui passes the agent's
  capabilities for its hosts, so upgrading this package alone turns this on there. If you pass
  them, you may notice that:
  - A tool a wrapper hides is `refused`, and a save does not bind it. A wrapper that asks for
    approval, such as `approval_required`, refuses a refresh, and a click a person agreed to still
    runs. A save cannot see a rule that holds only the call, so such a read can be saved and is then
    refused on each refresh.
  - A wrapper cannot permit a tool: `SetToolMetadata` adding a `readOnlyHint` does not make it
    refresh. One that marks a tool as a write stops its refresh, and so does one that replaces
    `annotations` without a `readOnlyHint`, unless `read_only_tools` names the tool. One that
    replaces the toolset inside it, as `visit_and_replace` does, is `refused`.
  - A wrapper may hand the tool another user, and the tool runs for that user, as on a run. Never
    hand it one with more rights than the viewer.
  - A wrapper can change the arguments and the answer. The audit line shows the arguments from
    before. One that answers without calling the tool, from a cache for example, is `refused`.
  - A wrapper that raises, or needs a live run or the run's model, makes the call `failed`. So
    does one that swallows an error of the toolset's tool listing.
  - Wrappers that only change how a model reaches a tool, or how a run carries out the call, are
    left out and stop nothing: `ToolSearch`, the loader of deferred capabilities, `CodeMode`,
    `IPythonCodeMode`, `ToolBridge`, `BackgroundTools`, `ReportToolErrors` and the durable engines.
    **A code mode of your own is not on that list, so every tool it hides is `refused`.** To keep
    those tools in saved widgets, have the wrapper pass them through where `ctx.run_id` starts with
    `widget-`.

  See [The hooks of a capability](https://artui.github.io/django-spec-agents/widgets/#the-hooks-of-a-capability).

### Documentation

- **The `[harness]` examples work with pydantic-ai-harness 0.81**, and the page names it as the
  version they need. There, a compaction strategy takes no `max_messages`: pydantic-ai's
  `CompactionThreshold` decides when to compact. The page also says that a compaction emits
  `CompactionStartEvent` and `CompactionEndEvent`, and that `Skills` reads from a workspace and
  needs the harness's own `skills` extra. The `[harness]` extra still accepts 0.69 and newer.

## [0.49.0] — 2026-12-15

### Added

- **A saved widget's button can run on one click.** `run_widget_action` takes `one_click`. With
  `True`, the first call runs the tool and answers `ok`. The default still answers `consent` with
  a card. The binding and argument checks, the rule for a shared widget and the viewer's
  permissions stay, and a tool that raises its own approval counts as approved. The audit line
  says that nobody was asked, with `answered_by="host"`. Set it only for a binding your code
  wrote, never one a model proposed, and decide it at each click rather than store it with the
  widget. Nobody sees the arguments first, so send the amount or version the person saw and have
  the tool refuse when it changed. A repeated post runs the tool twice.
- **One click also runs a connector's tool**, the one exception to the rule that only a person on
  the approval card approves one. Your code marked the button and the viewer pressed it, but nobody
  saw the arguments first. It holds even where the viewer never chose "always allow". The viewer
  must still have connected the connector and be allowed to call the tool.
- **A live widget can be fed by more than 8 tool calls.** `compile_recipe` takes `call_limit`,
  8 by default and 50 at most; any other number raises `ValueError`. Before, the data that needed
  a ninth call stayed frozen. A limit above 20 also shows the model that many calls of the chat,
  as far as their results fit in 200 KB. The other limits stay: 1 MB of results, 64 KB for one
  value and 5 seconds. Before you raise it:
  - Each refresh makes every call, one after another in django-ag-ui, for each viewer.
  - The calls are fixed when the widget is saved, so a higher limit does not let a widget look
    up each new row. Give the model a tool that returns the list with its details.
  - A release before this one cannot read a recipe of more than 8 calls. Upgrade every process
    first. A recipe saved under a higher limit is still read after you lower it.

  See [How many calls a widget may make](https://artui.github.io/django-spec-agents/widgets/#how-many-calls-a-widget-may-make).

### Changed

- **The `[mcp]` extra needs django-spec-mcp 0.20.0**, the first with `tool_gate`.
- **`build_tool_catalog` needs a `user` for a server that lists its tools per caller**: one with a
  `tool_gate`, `FILTER_LISTINGS_BY_PERMISSIONS` or `PER_CALLER_TOOL_SCHEMAS`. Without one it raises
  `ValueError`. Pass an `AnonymousUser` for a visitor who is not logged in. Any other server works
  as before. **If you use django-ag-ui's tools endpoint with such a server, upgrade to 0.49.0 only
  together with django-ag-ui 0.111.0.** An older django-ag-ui passes no user, and nothing stops pip
  from installing the two together, so the endpoint fails until both are upgraded.
- **A saved widget now runs two hooks of the capabilities you pass**, `prepare_tools` and
  `before_tool_execute`, on a refresh, a click and a save. Before, no hook ran, so a tool that a
  capability hides or stops on a run still ran here. If you pass no `capabilities`, nothing
  changes. django-ag-ui already passes the agent's capabilities for its hosts
  (`capabilities=[agent.root_capability]`, as of 0.109.0), so upgrading this package alone turns
  the hooks on there. If you pass them, you may notice that:
  - A tool a hook hides or stops is `refused`, and a save does not bind it. A hook cannot permit
    a tool: one that marks a tool as read-only does not make it refresh. It can change the
    arguments, after the person agreed to the card: the tool runs with the changed ones, and the
    audit line shows them.
  - A `ToolGuard` among the capabilities counts even without `guard=`. A tool it holds for approval no
    longer refreshes, even where `read_only_tools` names it. A click a person agreed to still runs.
  - A hook that raises, or needs a live run or the run's model, makes the call `failed`.
  - A hook with a model of its own asks it on every refresh, and `StepPersistence` stores each
    replayed call as started and never as completed.

  No other hook runs, `get_wrapper_toolset` included, so a rule a capability adds by wrapping its
  toolset does not hold here, and a capability given as a function still gets none. See
  [The hooks of a capability](https://artui.github.io/django-spec-agents/widgets/#the-hooks-of-a-capability).

### Fixed

- **The tool catalog no longer shows a tool that the MCP server hides from the caller.**
  `build_tool_catalog` takes `user` and `request`, and shows the tools and arguments the server's
  own listing shows them. Before, it showed everyone the name, description and argument labels of
  every tool. Nobody could call a hidden tool through it. See
  [Whose tools the catalog shows](https://artui.github.io/django-spec-agents/tools/#whose-tools-the-catalog-shows).
- **`agent_store_strip_inline_bytes` also strips a file a tool queued with `ctx.enqueue`.** Such a
  file is stored inside an activity message, and the command did not look there, so it reported
  nothing to reclaim and the thread kept the base64. Run the command again after upgrading to
  reclaim what older versions left. A delivered message that was only a file stays, with an empty
  `content`, so no row is deleted and the thread still loads.

## [0.48.0] — 2026-12-14

### Added

- **A saved widget can use a tool that a capability brings.** `replay_tool_call`,
  `run_widget_action`, `compile_recipe` and `bind_actions` take an optional `capabilities`. Pass
  `[agent.root_capability]` beside `agent.toolsets`. Without it, such a tool failed in a refresh
  and a click, and a compile and a bind did not find it. Consent and the guard apply as before.
  A capability's hooks, such as `prepare_tools`, do not run here.

### Fixed

- **A refresh, a click, a compile and a bind never run a capability given as a function.** One
  with an `id` was run, outside any run, before the call failed. A replay or a click that needs
  its tool is now `unavailable` instead of `failed`, and the audit line says why.

## [0.47.0] — 2026-12-14

### Added

- **A saved widget's buttons work.** `AbstractWidget.actions` records which tool each button
  calls and where its arguments come from, and `WidgetDraft.actions` saves it.
  `run_widget_action` takes one click. It first answers `consent` with a card, the tool and its
  arguments, and runs the tool as the viewer only when the click comes back with that card's
  token. A tool name that a client sends is never read.
- **`bind_actions` proposes the bindings when a widget is saved.** A model picks for each button
  among the tools you list in `action_tools`, and sees neither the chat nor the widget's data.
  Code can write an `ActionBinding` instead. The model can pick the wrong one of your tools, and
  the consent card is what catches that. See
  [Buttons](https://artui.github.io/django-spec-agents/widgets/#buttons).
- **`surface_actions`** lists the actions a surface's buttons send.

### Changed

- **Your widget model needs a migration.** `AbstractWidget` has a new `actions` column, empty
  by default, so run `makemigrations` and `migrate`. Widgets already saved keep working, and
  their buttons are bound to nothing until they are saved again.

## [0.46.0] — 2026-12-13

### Added

- **`agent_store_prune_snapshots`** deletes the snapshots that earlier releases left behind,
  by the same rule as a save. `--dry-run` reports the count.

### Changed

- **Breaking: a conversation's messages are rows, and `StoredConversation.messages` is gone.**
  `DefaultConversationStore` keeps each message in a `StoredMessage` row and writes only from
  the first one that changed. Every save used to write the whole transcript again: over a
  thread of 200 turns, PostgreSQL logged 125 MB for it and now logs 1.6 to 3.1 MB.
  **Stop every process on the old version before you run `migrate`**: the migrations copy
  every thread and then drop the column, and what an old process saves meanwhile can be lost.
  `migrate django_spec_agents_store 0011` goes back. Code that read the column calls the
  store's `load`, or reads `conversation.message_rows` in `position` order. The
  `ConversationStore` protocol is unchanged, as is a store built on `ModelConversationStore`.
  See [Upgrading to 0.46](https://artui.github.io/django-spec-agents/storage/#upgrading-to-046).
- **Two saves of one thread no longer overlap.** The second waits for the first to finish.
- **`agent_store_strip_inline_bytes` reads one message at a time** rather than a whole
  thread. Its options and its output are the same.
- **`DefaultStepStore` keeps a run's newest snapshot, not one per tool step.** Each save
  deletes the same run's snapshots that `latest_snapshot` can no longer return, so a resume
  or a fork reads what it read before. This saves disk, not write volume. If you read
  `StoredSnapshot` rows as a history, copy them before you upgrade: they are gone once the
  run saves again.

### Fixed

- **A save finds an attachment uploaded a moment before it, with a read replica.** It looked
  for the attachments a thread quotes on the replica, which may be behind; it now looks where
  it writes.

## [0.45.0] — 2026-12-13

### Added

- **A widget can be stored, with a policy for who sees and saves it** (`AbstractWidget`,
  `AbstractWidgetPin`, `WidgetPolicy` and `save_widget`, under `django_spec_agents.widgets`).
  A live widget is computed again for each viewer; a snapshot stays as it was saved. A live
  widget is refused while its recipe leaves any of its data neither computed nor frozen or
  binds a path that reads no call, and a shared one may freeze nothing. An expression can
  still hold a constant, and the checks cannot prove there is none, so review a recipe before
  it is shared. A snapshot cannot be shared until your policy allows it. Saving again judges
  the row as stored now, locked until the save ends, and refuses one that is gone.
- **`compile_recipe` writes a widget's recipe from the chat that drew it**
  (`widgets.compiler`). A model you name writes the expressions, and the server runs each
  draft on the results the chat stored. A path is bound only if it gives the saved data
  again, keeps its shape in `probe_shape` and passes a check for values of the chat written
  into it; the rest stays frozen. The check cannot find every copy, and `docs/widgets.md`
  lists what gets through. A wrong draft is told where it differs, and three drafts is the
  most. The model never names a tool or an argument, and a call that a refresh would refuse is never in a recipe. A date such as
  "this month" becomes a parameter only where the chat's own time proves it. The result says
  what is bound, why the rest is not, and the tokens used; one `widget.compile` audit event
  records it without the data.
- **`probe_shape` takes a `deadline`**, a `time.monotonic()` value. A path not checked by then
  is an issue that says so. Without one it runs to its end, as before.
- **A system check, `django_spec_agents.E004`**, fails for an installed widget model with no
  policy.
- **`uncovered_pointers`** lists the values of a widget's data that a recipe does not account
  for.

## [0.44.0] — 2026-12-13

### Added

- **A widget's recipe computes its data again with no model** (`widgets.recipe`). A recipe
  is a JSON document (`widget-recipe` version 1, with `parse_recipe`, `dump_recipe` and
  `recipe_schema`) that holds the calls to replay, parameters such as `month_start` dated in
  the recipe's own timezone, and a JSONata 2 expression for each place in the widget's data.
  `resolve_arguments` and `resolve_parameters` date it at an instant you pass.
- **`RecipeEvaluator` runs those expressions in a child process under hard limits**: 256 MB
  of address space, 2 s of CPU, 5 s in all and two children at once. A path that fails says
  why in a `RecipeErrorCode`, and one that ends the child costs only itself and the paths
  after it. Where no child can start, every path is `unavailable`: nothing is evaluated in
  the web process. It is for Linux; macOS has no memory limit, so use it there for
  development only, and Windows is unsupported. `$now()` and `$millis()` answer the instant
  you pass, so an answer can be computed again; `$random`, `$shuffle` and `$eval` are refused.
- **`probe_shape` finds a recipe that will not keep its shape**: it runs the recipe again on
  no rows, on each row alone and on doubled rows. `same_value` compares an answer with the
  saved one. See [Saved widgets](https://artui.github.io/django-spec-agents/widgets/).

### Changed

- **`jsonata-python>=0.7.2` is a new core dependency.** Only the child process imports it.

## [0.43.0] — 2026-12-12

### Added

- **`replay_tool_call` makes one saved tool call for a viewer with no agent run**
  (`django_spec_agents.widgets.replay_tool_call`), so a surface an agent drew can be
  refreshed without a model. It finds the toolset by its leaf's id among those passed in,
  keeps every wrapper around it, and calls it under the viewer's `deps`. In `refresh` mode
  only a tool that declares `readOnlyHint`, or that the host names, runs, and only when a
  run would not ask a person first; in `action` mode anything else runs with the caller's
  `consent=True` and not otherwise. It answers a `ReplayResult` whose status is `ok`,
  `refused`, `unavailable`, `failed` or `client`, with a value for `ok` alone and no reason
  for the others: the reason is on the call's `AuditEvent`, recorded with
  `started_by="widget"`.
- **`apply_path_outcomes` puts those results into a widget's saved data**
  (`django_spec_agents.widgets.apply_path_outcomes`) by JSON Pointer. Every path whose
  status is not `ok` is emptied, so a viewer never reads what the saver saw there. See
  [Saved widgets](https://artui.github.io/django-spec-agents/widgets/).

### Fixed

- **A tool call is audited whatever its arguments hold.** A tool that took a dictionary
  with keys that are not text, such as `dict[date, int]`, ran and then raised `TypeError`
  while its `AuditEvent` was built, so the side effect had happened, the run failed and
  nothing was recorded. `arguments_repr` now writes such keys as text, and puts a marker
  where a value is circular, nests past 64 levels, cannot be printed or comes after
  100,000 others. Arguments JSON can write keep the text they had.

## [0.42.0] — 2026-12-10

### Changed

- **The kernel floor is `django-service-specs>=0.43.0`**, in both `[specs]` and `[mcp]`.
  A spec that presents affordances adds an `affordances` object to every row, and the
  kernel's `output_field_roles` now names it a handle, so a catalog entry's `result`
  carries `"affordances": {"role": "handle"}` and a client that draws titled rows hides it
  with the other handles instead of drawing it as a content field.

## [0.41.0] — 2026-12-10

### Added

- **`build_tool_catalog` describes a spec tool's result rows.** An entry from
  `service_specs=` or `mcp_server=` carries `result`, `{"rows"?: "items", "fields":
  {name: {"role", "kind"?}}}`: the kernel's `output_field_roles`, read off the
  projection the payload goes through (an MCP tool's binding's), so a client can draw a
  list as rows titled by their label and hide their handles. `rows` names the payload
  key holding a list's or a page's rows and is absent for a single row; a registry tool
  and a spec with nothing marked have no `result`. The model-facing and MCP schemas are
  unchanged.

### Changed

- **The kernel floor is `django-service-specs>=0.42.0`**, for `output_field_roles`, in
  both `[specs]` and `[mcp]`: the catalog reads it for an MCP server's tools too, so
  `[mcp]` now declares the kernel rather than taking django-spec-mcp's lower floor.

## [0.40.0] — 2026-12-09

### Added

- **`DefaultConversationStore(scope=...)`**: two mounts over one `StoredConversation`
  table each list, load, rename, unlink and delete only their own threads. The scope is
  the mount's agent id, the notion `ThreadRef.scope` already names, and a child saved in
  one comes back from `DefaultChildSessionIndex` with it. Migration
  `0011_conversation_scope` adds a nullable `scope` column and keys a thread by
  `(owner_id, scope, thread_id)`; existing rows stay NULL, the partition a store with no
  scope keeps reading and writing, so `scope=None` behaves as before. A mount given a
  scope no longer sees the threads it saved without one.

## [0.39.0] — 2026-12-09

### Fixed

- **`build_tool_catalog` lists a spec's arguments under the stamp its route lists the
  tool with.** An MCP server's tool is described under
  `build_call_context("mcp", action=<tool name>)`, as django-spec-mcp's `tools/list`
  describes it, and a service spec under `build_call_context(AGENT_TRANSPORT,
  action=<tool name>)`, as `SpecToolset` offers it. A filter a FilterSet's
  `filters_for_call` drops for that route is no longer listed in the catalog, where a call
  under the same stamp refused it as unknown.
- **`SpecToolset` offers a tool under the tool's name as `action`**, as each of its calls
  is stamped. A FilterSet whose `filters_for_call` keeps a filter for one tool by
  `call_context["action"]` was refused nothing at call time but had the filter left out of
  the tool's schema.

### Changed

- **The kernel floor is `django-service-specs>=0.41.0`**, the release that asks a
  FilterSet's `filters_for_call` per call.
- **`AGENT_TRANSPORT` is defined in `django_spec_agents.types.agent_transport`**, so the
  host's tool catalog reads it without importing `spec_tools`.
  `django_spec_agents.spec_tools` and `django_spec_agents.spec_tools.types` still export
  the same string; the leaf module `django_spec_agents.spec_tools.types.agent_transport`
  is gone.

## [0.38.0] — 2026-12-08

### Added

- **`Guide.metadata` holds a guide's host metadata.** `parse_guide_md` keeps every
  `metadata` key outside `django-spec-agents.*` as `(key, value)` pairs in file order, so a
  host's `visible(request, guide)` can gate on a key such as `requires-permissions` without
  parsing the `SKILL.md` again. `hash(guide)` still works.
- **`GuideSelection.withheld` names each guide a run does not offer, and why.** Each is a
  `WithheldGuide` with a `WithheldReason`: `NOT_VISIBLE` (recorded by `Guides`),
  `MISSING_TOOLS` with the missing names, or `ROUTE`. A guide over the budget is still
  offered in the catalog.
- **`load_app_guides(apps=...)` reads only the app labels it is given**, in
  `INSTALLED_APPS` order, so a third-party app shipping a `SKILL.md` that is not a guide no
  longer fails startup. An unknown label raises `LookupError`. `apps=None` keeps reading
  every installed app; the docs recommend passing labels.
- **`kept=` keeps a loaded guide offered across a route change.** `Guides` and
  `select_guides` take the names of the guides a thread already loaded through
  `load_capability`. A kept guide skips the route check only, goes to the catalog, never to
  `loaded`, and pydantic-ai keeps its loaded text in effect with no new load. Auto-loaded
  guides still drop on a route change. A single string passed as `kept` raises `TypeError`
  rather than matching guide names by substring.

### Fixed

- **A guide's `metadata` line indented deeper than the first entry is refused.** It was
  read as a flat key, so a nested `django-spec-agents.tools` could pass as a real one.
- **A YAML list under `metadata` gets an error naming lists and nested maps**, and that a
  list is written as one space-separated line, instead of asking for quotes or a generic
  error. That covers a block list (`- item` lines), a flow list (`[a, b]`), a flow map
  (`{a: b}`) and an empty value.

### Documentation

- The guides page says that every catalog entry's description rides every run (keep them
  short at 30 or more guides; the budget covers auto-loaded bodies only), that reference
  content belongs behind a tool rather than in a guide, how `apps=` avoids a third-party
  `guides/` folder, and how `kept=` carries a loaded guide across a route change.

## [0.37.0] — 2026-12-08

### Added

- **`ConnectorToolset.left` says why a run's connector left the run.** It is
  `"not_connected"`, `"unreachable"` or `None`, read-only and final once the run's
  `get_tools` has returned. It is classed from the credential the run resolved, never a
  second store read. The model is told the matching reason: "the user has not connected
  it; they connect it with Connect" for a per-member connector, "no one has connected this
  shared connector; an editor connects it" for a shared one with no key, and the unchanged
  unreachable wording for every other failure, a token refresh that raised included.
- **Guides: operator instructions shipped with the code, offered per route and per tool.**
  The new `django_spec_agents.guides` package reads a guide from a `SKILL.md` with
  `parse_guide_md` (its `metadata` names `django-spec-agents.routes`,
  `django-spec-agents.tools` and `django-spec-agents.auto-load`; it refuses `when_to_use`,
  `allowed-tools`, `user-invocable` and `disable-model-invocation`), from every installed
  app's `guides/` directory with `load_app_guides()`, or from a `Guide` declared in code.
  `Guides(guides, request, *, tool_names, route=None, visible=None, budget=...)` offers each
  guide as a deferred capability, withholds one naming a tool the run lacks, one whose
  routes miss the caller's route and one `visible` refuses, and `loaded_instructions()`
  returns the route-matched auto-load guides that fit the character budget (8,000 by
  default), whole and in declared order. `select_guides` is the same rule as a pure
  function. `StoredSkills(exclude=)` leaves out a stored skill sharing a guide's name, with a
  logged warning. `parse_skill_md` is unchanged and still refuses `metadata`.
- **`check_guides` turns a broken guide into a startup error.**
  `check_guides(guides, *, tool_names, reserved_names=(), budget=...)` returns Django
  `Error`s, and the host registers it: `django_spec_agents.E004` for a guide naming a tool
  missing from `tool_names`, `django_spec_agents.E005` for a guide named as a reserved or
  code-registered skill or the bundled `create-skill`, and `django_spec_agents.E006` for an
  auto-load guide over the budget, which can never auto-load.

### Changed

- **A per-member connector the member has not connected sends its server nothing.** Each
  run resolves the connector's credential once, before it builds a client; with none, a
  connector without `shared_credential` makes no connection and leaves the run as
  `"not_connected"`. A public server reached through a per-member connector now needs
  `shared_credential`: a shared connector with no key still connects with none.

## [0.36.0] — 2026-12-07

### Added

- **A connector's view calls its own connector's tools, app-only ones included.**
  `ConnectorToolset.call_tool_for_view(name, arguments, audit_logger=..., answered_by=None,
  organization_id=None, ip_address=None)`
  refuses, with `ConnectorViewRefusedError`, a tool the connector does not allow, one not
  in the approved snapshot or changed since, one not visible to apps, an `answered_by`
  mark, a call past `call_timeout` and a result over `max_result_bytes`. Otherwise it
  delegates to `MCPToolset.call_tool_for_app`. A stored always-allow never applies. Each
  call is audited with `AuditEvent.started_by="view"`, as a failure when the result's
  `isError` is set; a logger that raises is logged and its event dropped. The new `list_connector_tools`
  returns a server's model tools and its app-only tools (`_meta.ui.visibility` is
  `["app"]`) apart. `ApprovedTool.app_only` marks an app-only entry and is part of the
  match. An app-only tool is never offered to a model run, nor named to it as
  unavailable. A 0.35.0 snapshot loads and saves unchanged.

### Fixed

- **`connector_view_toolset` raises `ConnectorNotConnectedError` when the member has not
  connected.** A connector without `shared_credential` whose store holds nothing for the
  user connected unauthenticated; it now raises the new exported error before building a
  client, so a route reads the store once and answers "Connect" from the error. A shared
  connector still connects with `None`.

## [0.35.0] — 2026-12-04

### Added

- **`connector_server_toolset(connector, auth, http_client=...)`.** The connection borrows
  the client the caller passes, built with `connector_http_client` and the connector's
  `url_policy()`, and the caller closes it. Without one the toolset gets a new client as
  before, which nothing closes.

### Fixed

- **`connector_view_toolset` closes the HTTP client it builds.** The connector's
  `MCPToolset` borrows its guarded client and never closes it, so every view load left one
  client open. The returned toolset now owns that client and closes it when its outermost
  `async with` exits, including when connecting failed. A view toolset therefore serves one
  load: enter it, read, and build a new one for the next load; entering it again raises
  `ConnectorViewRefusedError`. A caller that reads without entering the toolset keeps
  working and keeps the old leak; enter it to have the client closed. The three arguments
  and the return type are unchanged.
- **A run closes the HTTP client each connector connected with.** `connector_toolsets`
  handed each connector's `MCPToolset` one client per call, borrowed by every run's copy
  and never closed, so each call left one client open per enabled connector. Each run now
  connects on a client of its own, which the run's toolset closes when the run exits it,
  also after a failed connect, a credential that could not be resolved, or a cancelled
  run; a cancellation still propagates and cannot cut the close short. The toolsets
  `connector_toolsets` returns are templates that never connect, and one template list
  still serves several runs. What a caller passes and gets is unchanged.

## [0.34.0] — 2026-12-03

### Added

- **A connector tool's MCP Apps view, approved with the tool, read through
  `ConnectorToolset`.** `ApprovedTool` gains `view_uri`, which `snapshot_tool` records from
  the tool's `_meta.ui.resourceUri` (or the flat `ui/resourceUri`) and
  `AbstractConnector.set_approved_tools` stores (an entry without one is stored as before);
  it never decides whether a tool matches its snapshot. A run passes a tool's `mcp_app`
  record to the stream only when the record's own `resource_uri` is the approved
  `view_uri`. When the view changed after approval, or the snapshot was stored before views
  (`view_uri` is `None`), the record is removed and the tool keeps working as a plain
  result, so no connector shows a view until an editor approves its tool again.
  `ConnectorToolset.read_view(uri)` is the one way a route reads a view: only a `ui://`
  URI equal to the `view_uri` of a tool the connector allows and the user approved, and
  only a single `text/html;profile=mcp-app` item. HTML over the new
  `ConnectorLimits.max_view_bytes` (1 MiB, decoded) and a server slower than the new
  `view_timeout` (15 s) are refused with a `ConnectorViewRefusedError` that names the rule;
  nothing is truncated. `_meta.ui` falls back to the resource's listing entry. Views are
  read-only: no tool call reaches a connector from a view. The new
  `connector_server_toolset(connector, auth)`, moved from django-ag-ui's
  `connectors.utils.server_toolset`, is the connector's `MCPToolset` with the guarded
  cookieless client and no server instructions, and `connector_toolsets` builds every
  run's connection with it; `connector_view_toolset(connector, store, user)` wraps it with
  the credential the store holds for `user`.
- **A credential can be a token pair the library refreshes.** `Credential` widens to
  `httpx2.Auth | str | TokenPair`. A `TokenPair` holds an access token, its refresh token
  and a timezone-aware expiry; a store returns one, and a subclass implements
  `refresh(client)` with what its grant needs. The new `connector_credential(connector,
  store, user)` resolves what a user connects with: a pair within a minute of expiry is
  refreshed on the connector's guarded `connector_http_client` and saved back through
  `CredentialStore.save` under `credential_user`, and a failed refresh takes a credential
  another run saved meanwhile. `connector_auth(connector, store)` is the same resolution
  as an `MCPToolset` `auth` for the run's user. A store that returns a string or an
  `httpx2.Auth` connects as before, and neither protocol gains a method.

### Documentation

- **An `AuthorizationFlow` makes its requests through `connector_http_client`.** The
  Connectors page now says that discovery, client registration and the token exchange go
  through the connector's guarded client, with its outbound bounds and SSRF guard, and its
  example flow builds that client; a token pair's refresh runs on the same client.

### Fixed

- **A connector tool with an MCP App view is measured by what the model receives.** The
  result ceiling (`ConnectorLimits.max_result_bytes`) measured the whole `ToolReturn` that
  pydantic-ai's `MCPToolset` returns for a tool naming `_meta.ui.resourceUri`, including
  the raw MCP App record in its metadata, which never reaches the model. A view tool whose
  model value fit, about a third of the measured size, was refused. The check now measures
  the `ToolReturn`'s `return_value` and `content`; the record still reaches the stream
  unchanged, and a plain result is measured as before.

## [0.33.0] — 2026-12-02

### Added

- **A connector can carry one credential for everyone.** `AbstractConnector` gains
  `shared_credential` (default off): when set, the credential is the connector's, such
  as a company-owned API key, kept by the store under `user=None`, and every member's run
  connects with it. The new `credential_user(connector, user)` holds the rule (`None` for
  a shared connector, else `user`); the resolver calls it, and a host calls it at every
  store call, so a custom `CredentialStore` must accept `user=None` once a host sets the
  flag. A concrete connector model needs a migration for the new field. Approval is
  unchanged: every call still asks the member running it. See
  [One credential for everyone](https://artui.github.io/django-spec-agents/connectors/#one-credential-for-everyone).

### Changed

- **"Always allow" is honoured only for a caller who can write the connector.**
  `connector_toolsets` skips approval for a stored always-allowed tool only where both
  `policy.can_write` and `policy.can_always_allow` admit the request; before, a policy that
  admitted a member to always allow let an editor's answer skip approval in that member's
  run, under the member's credential. A member who may use but not edit a team connector is
  now asked on every call.
- **Removing a connector revokes every member's credential for it.** The new
  `delete_connector(connector, store)` calls the store's `revoke_all(connector)`, then
  deletes the row; a revoke that raises keeps the row. Before, an editor revoked only the
  caller's credential, so the other members' stored credentials for a team connector
  stayed. Breaking for a custom store: a `CredentialStore` must now implement
  `async def revoke_all(self, connector) -> None`, forgetting every principal's credential
  for that connector. A queryset delete or a tenant cascade revokes nothing. See
  [Removing a connector](https://artui.github.io/django-spec-agents/connectors/#removing-a-connector).

### Fixed

- **A connector whose server refuses the connection leaves the run instead of ending it.**
  A connector the user has not signed in to (its server answers 401), one that is down,
  one whose address is refused at connect time, one whose credential the store fails to
  give, or one whose tool listing fails no longer
  ends the whole run with the MCP client's error: the run goes on with every other
  toolset, the model is told that connector's approved tools are unavailable (not
  reachable, or not signed in; no server detail), and the failure is logged as a warning.
  A cancelled run stays cancelled. A connector's tools are listed once per run rather than
  once for the tools and again for the instructions.
- **A bridged tool carries its MCP annotations in its metadata.** The `[mcp]` bridge now
  keeps each tool's `annotations` under `metadata["annotations"]`, so a bridged tool with
  `readOnlyHint` true reaches an answer run that keeps read-only tools without being named.

## [0.32.0] — 2026-12-01

### Added

- **A row's link names the tool to call, as on spec-mcp.** When a spec's rows carry
  `affordances` whose target is a spec this toolset also serves, each available link's
  entry gains `tool`, that tool's name, and `arguments`, the row's values for the target's
  reads less those its `tool_server_arguments` fill. A target no tool holds, a target two
  tools hold and a refused link keep their answer as before. The arguments are read before
  the audience projection, as spec-mcp reads them, and the return schema names the two keys
  on each linked answer. The default `render_output` is now the kernel's `present`, the
  links, then `project_payload`: an override that wants the links calls `super()`, since
  `present_for_audience` names no tool. See
  [Links between tools](https://artui.github.io/django-spec-agents/spec-tools/links/).

### Changed

- **The toolset merges a spec's `metadata["json_schema"]` through the kernel.** The
  fragment reaches the tool's parameters and return schema through django-service-specs'
  `with_schema_fragment`, and a malformed one is refused at build by its
  `spec_schema_fragment`, in place of the toolset's own copy of both. What a tool
  advertises is unchanged: the pinned schema dump and the fragment tests pass as they were.
  The reserved paging arguments and the tool-name rule are the kernel's `PAGING_ARGUMENTS`
  and `PORTABLE_NAME`. The `[specs]` extra requires django-service-specs 0.40.0.
- **A spec whose link cannot bind is refused when the toolset is built**, naming the tool:
  a link binding a read to a field the rows lack, to one marked `HIDDEN`, or leaving a
  required read of its target unbound, whether or not the target is mounted. Before, the
  toolset never read the link and served the spec; spec-mcp refuses it at every call.

## [0.31.0] — 2026-12-01

### Added

- **`@tool(summary_template=...)`: a tool-call label filled from the call's arguments.**
  `"Search orders for {query}"` is stamped at the schema root as `x-summary-template`
  (`X_SUMMARY_TEMPLATE_KEY`) and carried in the tool's `build_tool_catalog` entry as
  `summary_template`; a client fills each `{name}` placeholder from the top-level argument
  of that name and keeps `summary` when it cannot. Every placeholder must name a parameter
  of the tool: registering it raises `ValueError` otherwise. A tool without a template
  produces the same schema and catalog entry as before.
- **The hand-built schema labels choices, formats dates and marks hidden arguments.** An
  `Enum` (Django `TextChoices` and `IntegerChoices` included) or a `Literal` parameter is
  `oneOf: [{const, title}]`, with `type` when every value shares one: a choice's title
  is its `label`, kept lazy when it is a `gettext_lazy` string so the catalog resolves it
  per request; a plain `Enum` member's is its name and a `Literal` value's its text. A
  `date` is `{"type": "string", "format": "date"}` and a `datetime` `format: date-time`.
  `Field(json_schema_extra={"x-hidden": True})` stamps `x-hidden` (`X_HIDDEN_KEY`) on the
  property, for a readable view to leave out. Each of these was an empty fragment before;
  a schema with none of them is unchanged. A value pydantic cannot render as JSON still
  falls back to an empty fragment.
- **The tool catalog says how to show each argument.** A `build_tool_catalog` entry may
  carry `arguments`: per top-level argument its `title`, `format`, choices as
  `oneOf: [{const, title}]` and `x-hidden`, projected from the tool's input schema and
  nothing more of it. A registry tool's comes from its binding's schema; an MCP server's
  tool and a service spec's from the kernel's caller schema, which states formats and
  choice labels but no title or hidden flag. A title that only prettifies the argument's
  name (pydantic's) and choices whose titles only repeat their values are left out, and
  lazy strings are rendered when the catalog is built. An entry with nothing to project
  is unchanged.
- **Connectors: every call asks, only what the user approved runs, and each call is
  bounded and audited.** `connector_toolsets` now returns a `ConnectorToolset` around each
  connector's `MCPToolset` (its `wrapped`; the id is still `connector-<pk>`), and takes
  `claimed=`, keyword-only and required: every tool name the run already offers. What
  this release settles:
  - **Approval on every call, with the tool guard off.** Each connector tool is offered
    as `unapproved` and refused again at call time unless approved, so a server's
    `readOnlyHint: true` no longer runs a tool unasked. A stored always-allowed name runs
    without asking only when `ConnectorPolicy.can_always_allow(request, connector, name)`
    admits it for the request that builds the run.
  - **Only allowed, approved tools are offered.** A tool needs its name in
    `allowed_tools` (`None` allows none, now enforced) and its name and schema hash in
    `approved_tools`. One renamed, re-described or re-schemed on its server after
    approval leaves the run and is listed to the model as unavailable, under the heading
    the `[mcp]` bridge and `SpecToolset` use, with the reason and that the user
    re-approves it. Only approved names are listed, never one a server advertises. A
    new tool nobody approved is left out quietly. `snapshot_tool(tool_def)` builds the
    snapshot entry from a listed tool, so an editor and a run hash the same thing.
  - **Names are namespaced and lose to the host's.** A tool is offered as
    `<prefix>__<tool>`: the prefix is the connector's name, lowercased, each run of
    other characters an underscore, at most 24 characters, `connector` when nothing is
    left, with `_<pk>` added to the connector saved later when two would share it, so adding a
    same-named connector never renames the existing one and the order `visible` lists
    them in changes nothing. A name outside
    `^[a-zA-Z0-9_-]{1,64}$` or in `claimed` is not offered, so a registry, bridge or
    spec tool of the same name keeps it.
  - **Bounds refuse rather than truncate.** `AbstractConnector.connector_limits()`
    returns `ConnectorLimits(max_result_bytes=262_144, call_timeout=60.0)`; a result
    over the ceiling (measured as JSON, binary in base64) or a call past the deadline
    fails as `ToolFailed`, as the bridge's own bounds do, with a message that tells the
    model to narrow the request. The session survives a call cut off at the deadline.
  - **Routines and children.** `pin_preapproved_tools` refuses a connector tool, and a
    call a `routine:` grant approved anyway fails. Only a person approves a connector
    call: an approval carrying any `answered_by` mark (a routine, an approval reviewer,
    any other granting capability) is refused at call time. `start_session` takes
    `connectors`, the prefixes whose tools the child gets; by default it gets none, and a
    passed connector's tools ask in the child too.
  - **Audit.** `AuditEvent` gains `connector_id` and `connector_host` (the connector's
    primary key and its URL's host), filled for every connector call and written by
    `LoggingAuditLogger` as `connector=` and `connector_host=`. As for every tool,
    nothing is recorded without an audit logger.

### Changed

- **Breaks for 0.30.0 callers.** Each of these changes what a caller or a stored value sees:
  - **`connector_toolsets` requires `claimed=`.** It is a keyword-only argument: pass every
    tool name the run already offers (registry, bridge, spec and attachment tools), or `()`
    when there are none.
  - **`allowed_tools=None` offers nothing.** 0.30.0 left it unenforced; a connector now
    offers a tool only when it is listed in `allowed_tools` and approved in the snapshot.
  - **`connector_toolsets` returns `ConnectorToolset`s, not `MCPToolset`s.** Each wraps the
    `MCPToolset` as `.wrapped`, so `isinstance(toolset, MCPToolset)` is false and an
    attribute read off the toolset goes through `.wrapped`. The id is still `connector-<pk>`.
  - **Connector tools are offered as `<prefix>__<tool>`.** A `ToolGuardConfig` list, an audit
    query or a label keyed on the server's own tool name stops matching; key it on the
    prefixed name.
  - **A `readOnlyHint` connector tool now asks.** One that ran unasked in 0.30.0
    now waits for the user's approval of the call, unless it is always allowed and
    `ConnectorPolicy.can_always_allow` admits that.
  - **An approval reviewer no longer answers a connector tool.** A host whose
    `ApprovalReviewerConfig` names a connector tool, or `"all"`, sees connector tools ask
    the person again: a reviewer's approval of one fails the call.
  - **A child session gets no connector tools** unless `start_session(connectors=...)`
    names their prefixes.
  - **`ToolBinding.input_schema` is no longer empty for an `Enum`, `Literal`, `date` or
    `datetime` argument.** Each was `{}` and is now a constraining `oneOf: [{const, title}]`
    or `format`, so a stored copy of the schema, or a client that validated against it,
    sees a stricter one.
  - **A choice's title may be a lazy `gettext_lazy` string, which is not a `str`.** A plain
    `json.dumps(binding.input_schema)` raises `TypeError`: serialise it with an encoder that
    knows lazy strings (`DjangoJSONEncoder`).

## [0.30.0] — 2026-12-01

### Added

- **Connectors: remote MCP servers a user connects, behind the `[connectors]` extra.**
  `django_spec_agents.connectors` ships the shape and the safety, and leaves the secrets
  and the rules to you. `AbstractConnector` is the model to subclass: `name`, `url`,
  `enabled`, an allow-list of tool names (`null` allows none), the approved snapshot of
  the server's tools (`ApprovedTool`, each a name and a `tool_schema_hash`), the tool
  names the user chose to always allow (empty by default), and no credential field.
  `ConnectorPolicy` asks `visible`, `can_write` and `new_connector` as `SkillPolicy`
  does, plus `can_always_allow`; personal and team connectors are its answer, not a
  field, and the system check refuses an installed model whose `connector_policy()`
  returns `None` (`django_spec_agents.E003`). `CredentialStore` and `AuthorizationFlow`
  are protocols with no implementation. `UrlPolicy`, the one default, allows https to
  global addresses only and refuses loopback, private, link-local, shared, multicast and
  metadata addresses, also when IPv6 carries them (mapped, NAT64, SIIT); `save()` and
  `clean()` check the URL, and every connect checks it again through
  `connector_http_client`, whose `GuardedTransport` resolves the host, checks every
  address and sends a copy of the request to the address it checked under its own name,
  so a name that rebinds to loopback after the save is refused.
  `connector_toolsets(policy, request, store)` builds one `MCPToolset` per enabled connector the caller sees, with the id
  `connector-<pk>`, the store's `get` for the run's `ctx.deps.user` as its `auth` (each
  run its own session as its own user), its own cookieless client, and
  `include_instructions=False`. Nothing reads the allow-list, the snapshot or "always
  allow" yet: offer connector tools only behind your own approval until the trust
  wrapping ships.

## [0.29.0] — 2026-12-01

### Changed

- **A spec's docstring is no longer a tool's description unless you opt in.**
  `SpecToolset`, `SpecCapability` and `build_spec_capability` take
  `docstring_descriptions=False`; off, a tool with no `descriptions=` entry gets an
  `UndescribedToolWarning` and reaches the model with no description, as on
  django-spec-mcp. To keep the old behaviour, pass `docstring_descriptions=True`. The
  docstring is read through the kernel's `spec_description`, so a `functools.partial`
  is described by the function it wraps, and `build_tool_catalog` reads it the same way
  for the tool card (where it was the partial's own docstring).

- **A denial about the caller is a tool result; only a denial about a row ends the
  run.** Under `ToolFailurePolicy` (on by default through `build_agent`), the kernel's
  `PermissionCheckDenied` with `stage` `"caller"` or `"scope"` raised by a `SpecToolset`
  tool's own spec, and its `PrincipalUnavailable` for the run's own deactivated user,
  reach the model as a failed result reading `The <tool> tool refused the call:
  <message>`, the refusal's own message whatever `include_detail` says, and the run goes
  on. The same denial from a function tool or a sub-agent still ends the run, since such
  a tool may have read a row first. A denial with `stage` `"target"`, one with no stage
  (a bare `NotPermitted`: a grant, a seeds carrier, a service's own refusal, a check
  raising its own denial) and Django's `PermissionDenied` (the MCP bridge's `-32006`
  among them) still end the run, because a sweep over ids could read a row's existence
  off them. django-spec-rest 0.18.0's `DRFPermissionCheckDenied` and
  `DRFPermissionCheckNotAuthenticated` carry the stage, so a DRF-checked spec is
  answered the same way. The default `reraise` set is unchanged. A `reraise=` tuple
  still overrides: a tuple naming `PermissionCheckDenied` or `PrincipalUnavailable` ends
  the run on a caller's denial too, while naming only `NotPermitted`, the base, keeps
  the answer. `SpecToolset` raises a `PermissionCheckDenied` from another spec a service
  dispatched inside its call as a bare `NotPermitted`, and its warning line names the
  stage. A project or test that expected a caller's denial to end the run names
  `PermissionCheckDenied` in `reraise`.

- **The `[mcp]` floor is `django-spec-mcp>=0.18.0`**, which floors the kernel at 0.39.0
  as `[specs]` does, so a spec reached through the bridge and one served in process both
  give the model a choice's value.
- **The `[specs]` floor is `django-service-specs>=0.39.0`.** Its agent projection keeps a
  choice field's stored value in a tool's result, where 0.38.0 replaced it with the
  display, and names each value's display in the output schema as a `oneOf` of `const`
  and `title`. The model reads `"In stock"` beside `"IN_STOCK"` and sends back the value
  the next call validates, where before it sent a display the call refused. A project
  whose own code read the display out of a spec tool's result reads the value now.

## [0.28.0] — 2026-11-25

### Added

- **`SkillScoping`: an optional `scope(request, skill)` on a `SkillPolicy`.** A policy
  that defines it says whether each skill is the caller's own, `"personal"`, or one
  another scope holds, `"shared"`; the two values are the new `SkillScope` literal, and
  both names are exported from `django_spec_agents.skills`. It is a separate runtime
  protocol, like `ReservedSkillNames` and `SkillScanning`, so `SkillPolicy` is unchanged
  and every policy written before it still type-checks and serves; a transport tests
  `isinstance(policy, SkillScoping)` and leaves the label out when it is false.
  django-ag-ui's skill editor carries it as the entry's `scope` key from 0.91.0. No migration.
- **The wake line, a child's report and a child's question are marked as not the user's
  words.** Their metadata has the key `origin` (`MESSAGE_ORIGIN_KEY`), its value a
  `MessageOrigin`: `wake`, `task_output` or `task_question`. A report and a question also
  have `task` (`MESSAGE_TASK_KEY`) with `taskId` and `threadId` (both the child's thread
  id), `agentName`, `outcome` (a report only, `ok` included), `questionId` (a question only:
  the child's `ask_parent` `tool_call_id`) and `body`, the child's words as plain text
  without the frame tags (with `user_joined`, ending in the joined line, as the frame does).
  The constants live in `django_spec_agents.child_sessions.types.message_origin_key`,
  `.message_task_key` and `.message_origin`. A report (`report_frame`, `DrainInbound`) and a
  question (`DrainInbound`) carry this in the part's `TextContent.metadata`, which the
  message history keeps and the model is never sent; its text stays framed. A field the
  queued message does not hold is left out: one queued by an earlier release has no `body`
  on a report and no `questionId` on a question, and one enqueued with no `sender` has no
  `taskId`, `threadId` or `agentName`. `ChildReport` now queues the unframed `output` and
  `ask_parent` the `question_id` beside the text. A `wake_thread` that starts an idle thread
  passes `prompt_metadata={"origin": "wake"}`, a new optional argument of
  `HeadlessRunner.start` and `run_to_first_stop`, for the runner to keep on the stored user
  message, but only to a runner that opts in by setting `accepts_prompt_metadata = True`
  (the new runtime protocol `PromptMetadataRunner`, exported from `django_spec_agents`). A
  runner that has not opted in is woken unmarked, as before, so django-ag-ui up to 0.90.0
  keeps working; `HeadlessFiring.prompt_metadata` carries it across a queue and
  `run_headless` passes it on. An answer, steering and a user's own prompt carry none.

### Changed

- The `ty` development floor is 0.0.101, the version the lock holds, since a test now runs
  `ty` on a sample policy and the lowest-declared-versions job installs the floor.

## [0.27.0] — 2026-11-24

### Added

- **`build_model_fallback`, a model fallback built at configuration time.** It returns
  Pydantic-AI's `ModelFallback` capability for `AgentConfig.capabilities`: when the
  agent's model fails, refuses or is cut off at `max_tokens`, the next model answers the
  same step, and `ModelResponse.model_id` names it. Each `"provider:name"` goes through
  the agent's own model builder, so a bad name or a missing key raises
  `ImproperlyConfigured` at startup, not on the first outage. `fallback_on` and `sticky`
  pass through; a fallback never reuses the agent's `api_key`.
- **A run that loops can be nudged or stopped.** `AgentConfig.loop_detection`, a
  `LoopDetectionConfig`, composes pydantic-ai-harness's `DetectLoops` (`[harness]`):
  `action="nudge"`, the default, tells the model which loop it is in and lets the run carry
  on; `action="error"` ends the run with `LoopDetectedError`. The repeat thresholds and the
  call window are its fields, `None` turning a check off, and `stream_checks=False` drops
  the checks within a streamed response. A child session stopped this way reports `failed`,
  its text now naming the loop (`The run was stopped in a loop (<pattern>): ...`) rather than
  the nudge addressed to the model. Only a child session's report carries the loop as its
  reason; a main or headless run the transport ends with `LoopDetectedError` records the
  outcome it records for any error, and names the loop only in the error message.
- **Spend limits on a mount.** `AgentConfig.spend_limits`, a `SpendLimitsConfig` of
  `SpendBudget`s, composes pydantic-ai-harness's `SpendLimits` (`[harness]`). A budget caps
  dollars, tokens or both over one run, conversation, UTC day or month, or all time, for the
  whole mount or, with `per_user`, for each acting user (runs with no authenticated user
  share an `anonymous` counter); `price` prices a response ahead of the `genai-prices`
  registry. A spent budget refuses the next request with `SpendLimitExceeded`, a
  `UsageLimitExceeded`, so the run ends as a usage limit ends it and a child session reports
  `budget`.
- **`DefaultSpendStore`**, the harness `BatchSpendStore` over two new store-app models,
  `StoredSpendCounter` and `StoredSpendMarker` (migration `0010_spend_store`), so every
  worker on one database enforces one budget, on PostgreSQL, or on SQLite with one process
  or `"transaction_mode": "IMMEDIATE"` (Django 5.1+; below it concurrent workers on SQLite
  can fail a write). All windows of one response apply in one transaction, a response
  presented twice counts once within `dedup_retain`, an expired window restarts at zero, and
  every `sweep_every` entries the store deletes expired rows without waiting on a row a
  writer holds. A key with a NUL character and a non-positive `dedup_retain` are refused.
  Build it once and share it.

## [0.26.1] — 2026-11-24

### Changed

- **`include_total` takes its count from the kernel.** The toolset passes the flag to
  `paginate_output` and `spec_output_schema`, which write `total` into the envelope and the
  return schema, in place of a private page class and a schema patch. Payloads and return
  schemas are unchanged, except that an override rebuilding the page from its class keeps
  `total` only through `dataclasses.replace` or `include_total=shaped.include_total`. The `[specs]` floor moves to `django-service-specs>=0.37.0`. The
  quickstart now says `include_total` never governs tools bridged through `[mcp]`.

## [0.26.0] — 2026-11-23

### Added

- **A reader can wait on a run's log.** `WatchableRunStore`, an optional protocol beside
  `RunStore` in the shape of `ResumableRunStore`, adds `wait(run_id, *, after, timeout,
  request)`: `True` once the log has an entry numbered above `after` or the run has ended,
  `False` at the timeout. A store without it still satisfies `RunStore`; a reader checks
  `isinstance(store, WatchableRunStore)` first. `DefaultRunStore` implements it by polling,
  one indexed read of the log's next number and end per tick, pausing 0.5 s and doubling to
  2 s while idle (`poll_interval=`, refused unless `0 < first <= largest`); the storage page
  shows a PostgreSQL LISTEN/NOTIFY store as a recipe.
- **`agent_store_prune_run_logs`** runs `DefaultRunStore.prune` with `--older-than` as the
  retention window (default `24h`) and `--dry-run`. Nothing called `prune` before; the host
  schedules the command.

### Changed

- **`DefaultRunStore.append` is one conditional update and the insert.** The held-lease check
  and the bump of the log's next number are one `UPDATE ... RETURNING` on PostgreSQL and
  SQLite 3.35 or later (an update and a read of the number elsewhere), where it was a locked
  read, a lease check, the insert and an update. A run that no longer holds a live lease, or
  has finished, still appends nothing and gets `None`, including an append that waited on
  the log row behind the run's `finish`.
- **`SpecToolset.render_output` is handed the tool's ceiling as `max_bytes`.** It is the
  tool's `max_result_bytes` (`None` when it has none), and the default uses it to decide
  whether a file fits. An override with a closed signature,
  `render_output(self, spec, result, *, ctx, projection)`, now raises `TypeError` at the
  call: add `max_bytes`, or take `**kwargs`, and pass it on to `super()`.

### Fixed

- **`read_attachment` reads and closes the attachment in a thread.** The handle was read
  on the event loop, so a remote `Storage` download blocked every other run on it. It
  now goes through `sync_to_async` on the same thread `ModelAttachmentStore.open` uses.
  The `AttachmentStore` docstring now says `open` must not block the loop.
- **`read_attachment` reads no more than `max_bytes + 1` bytes.** It read the whole
  file before checking its type or size, so a 10 MB zip was read in full and then
  described. A type that is neither textual nor in `media_types` is now closed unread, a
  file whose `ref.size` exceeds `max_bytes` is refused unread, and anything else is read
  up to `max_bytes + 1`, looping over short reads. The over-limit note now gives
  `ref.size`, or "at least N bytes" when the file outgrew an understated `ref.size`,
  where it gave the bytes read. A textual type over the limit whose bytes are not UTF-8
  now gets the over-limit note, as on the spec route, where it got the unread note.
- **A spec tool's file result is read with the project's `AttachmentInlineConfig`.**
  `SpecToolset`, `SpecCapability` and `build_spec_capability` take `attachment_inline=`, the
  config `read_attachment` is given, so one config governs both. Before, a file always met
  the default 4 MiB limit and the default media types: a raised `max_bytes` was ignored,
  and `media_types=frozenset()` still attached a spec tool's PDF or image. Without the
  keyword the defaults apply, as before.
- **A file over a tool's `max_result_bytes` is described, never refused.** It is inlined only
  up to the smaller of the config's `max_bytes` and the tool's ceiling; over it, the call is
  a success carrying the one-line note, which names the limit that fired. Before, a 1 MB
  PDF under a 256 KB ceiling was refused with the advice to add a filter or lower `limit`,
  while a 5 MB one, over the inline limit, came back as the note. A `FileResult` an override
  returns unrendered gets the same note when it is over the ceiling, and is closed. A note
  describing a file is final, never measured again however small the ceiling, and one
  naming the ceiling is logged as the `Result bound exceeded` `WARNING`, with the run's
  correlation fields.
- **A cancelled `read_attachment` still closes the handle.** A cancel during
  `store.open` left the handle open. Open and read now run as one shielded task, so a
  cancelled call finishes in its thread, bounded at `max_bytes + 1` bytes, and closes the
  handle.

## [0.25.1] — 2026-11-23

### Changed

- **A `kwargs=` key named like another seat's parameter is served as a namesake.** The
  `[specs]` extra's floor rises to `django-service-specs>=0.35.0`, whose namesake rule
  `SpecToolset` follows through the kernel's `spec_caller_input_schema` and
  `server_owned_keys`. A spec's `kwargs=` key named like a Validator field leaves the field
  the caller's, advertised and validated into `data` unless `input_data` fills it, and
  hands the provider's value to the service keyword; a target selector's `kwargs=` key
  named like a Validator field or a `reads` name reaches only the selector; a `many` spec
  offers the field in every row.
  Below 0.35.0 the kernel refuses each such spec when the toolset is built.

## [0.25.0] — 2026-11-23

### Added

- **A store can clear a child's parent link.** `UnlinkableConversationStore`, an optional
  protocol beside `ConversationStore`, adds `unlink_parent(thread_id, *, request)`, so a
  deleted parent can leave its children as ordinary threads. `DefaultConversationStore`
  writes NULL to the thread's parent columns and its lineage, owner-scoped, leaving its
  place in the list alone; `ScopedConversationStore` offers the method only over a store
  that has it, with the scope applied, and `ModelConversationStore` only to a subclass that
  defines the `_unlink_parent(thread_id, owner_id)` hook. A store without it still
  satisfies `ConversationStore`. Saving the thread again with a `parent` links it again.
- **A conversation names the routine whose firing started it.** `Conversation.routine_id`
  and `ConversationMeta.routine_id`, `None` by default; `DefaultConversationStore` keeps it
  in a new `routine_id` column (migration `0009_conversation_routine`), written when a save
  names one and left alone otherwise, as `parent` is. `run_agent_spec` passes the runner
  `routine_id=str(routine.pk)`, and `wake_thread` passes the one the thread stores.

### Changed

- **Breaking: `HeadlessRunner.start` and `run_to_first_stop` take `parent_run_id` and
  `routine_id`, and every caller passes both.** `parent_run_id` is the run a run comes
  from, for the runner to report as `RUN_STARTED.parentRunId`: `start_session` passes the
  parent run's id, a `wake_thread` resume the parked run's, any other start `None`.
  `routine_id` is the routine a firing runs, for the runner to save on the thread's
  conversation. `HeadlessFiring` carries both across a queue, and `run_headless` passes
  them on. A runner whose signature lacks either now fails every child start, wake,
  routine firing and `run_headless` firing with a `TypeError`: accept both, defaulting to
  `None`. django-ag-ui's `AGUIHeadlessRunner` is such a runner before 0.86.0, which
  accepts both and floors on this release.

## [0.24.1] — 2026-11-21

### Fixed

- **`wake_thread` acks a parked child's answers only after the run it resumes has
  started.** It acked them before `runner.start`, so a cancellation or a process death
  between the two lost them, and a cancelled start was not caught to enqueue them again.
  It now holds its claim on the child's inbox across the start, which keeps the resumed
  run's drain from taking the answers, and acks them once the start returns; a start that
  fails, is cancelled or dies before the run claims its thread leaves them pending under
  their own ids, in order, for the next wake; a wake cancelled once the run started lets
  the run's drain deliver them a second time, as the queue's at-least-once delivery
  allows. Two wakes racing on the same answers still start one run. While the wake holds
  the inbox, the resumed run's first read takes none of the thread's other messages
  either; they reach it at its next read. An answer is no longer enqueued again, so
  `wake_thread` can now be passed a `WakingInboundQueue`.

## [0.24.0] — 2026-11-21

### Added

- **`SkillScanning`: an opt-in content scanner on a `SkillPolicy`.** A policy with a
  `scanner` attribute, such as `pydantic-ai-harness`'s `ArtifactScanner` (the `[harness]`
  extra), has `create_skill`, `update_skill` and `import_skill_md` refuse a description or
  body the scanner flags with `InvalidSkillError` naming the field, and has `StoredSkills`
  and the `list_skills` tool leave out a stored row it flags. `SkillScanner` and
  `SkillScanResult` give the shape a scanner of your own needs. A policy without a scanner
  behaves as before, and the package imports nothing of the harness itself.

### Changed

- **Breaking: `waiting` is a tuple of every call a parked run waits on.** A thread parked
  on several deferred calls recorded and served one; it now records them all.
  `ThreadRunState.waiting`, `RunStop.waiting` and `ChildSession.waiting` are
  `tuple[RunWaiting, ...]`, empty when the thread is not waiting, where they were
  `RunWaiting | None`; `RunStore.finish` takes `waiting=` as that tuple, `()` by default.
  `finish` and `RunStop` raise `ValueError` unless `waiting` is non-empty exactly when the
  outcome is `WAITING`. A transport passes `(build_run_waiting(...),)` for one call, and
  reads `state.waiting` as a sequence (`not state.waiting` for "not waiting"). A store of
  your own changes `finish` to match.
- **`wake_thread` resumes a child parked on several questions** once an `ANSWER` is
  pending for each, mapping the waiting calls, in order, to the oldest answers. A thread
  waiting on any approval, or on more questions than there are answers, starts nothing.
  It pairs the answers under a claim on the inbox (`take`, then `release`), so of two
  wakes racing on one park, as a parent answering both questions at once makes, only one
  pairs and acks them; a wake that finds the inbox claimed starts nothing.
- **Breaking on the wire: a presented stop's `waiting` is an array.** `run_headless` and a
  routine firing present `waiting` as `[]` where they presented `null`, and as a list of
  calls where they presented one object. A result stored before 0.24.0, such as a job
  queue's record of a firing, keeps the old shape; nothing here rewrites it.
- **The `0008_waiting_calls` migration** rewrites a stored single call in
  `StoredThreadRun.waiting` and `prior_waiting` as a one-element list; unapplying it keeps
  each list's first call.
- **The `[specs]` extra needs django-service-specs 0.34.2**, whose dataclass presenter maps
  `tuple[X, ...]` as an array; below it `run_headless` refuses every stop, because
  `RunStop.waiting` is a tuple.

## [0.23.0] — 2026-11-18

### Added

- **`ResumableRunStore`: a run store that resumes a parked run once and gives a claim
  back.** A sub-protocol of `RunStore`, so a store written against `RunStore` alone stays
  one; a transport checks `isinstance(store, ResumableRunStore)` before using either piece.
  `DefaultRunStore` is one.
- **`claim(..., resumes=<parked run id>)`** wins only while the thread is `waiting` with
  that run as its `last_run_id`, in the claim's one conditional update, so of two resumes
  of the same park (a double click, two tabs) one wins. A refused resume raises the new
  `RunNotParkedError`, writing nothing and never answering busy; its `active_run_id`
  names the thread's live holder, if any. A claim without `resumes=` behaves as before.
- **`release(thread_id, run_id, *, request)`** gives back a claim the run still holds:
  the thread's status, reason, waiting record and `last_run_id` return to what they were
  before the claim, a thread no run had claimed reads as unknown again, and the released
  run's log is deleted, so its id may be claimed again. A transport whose enqueue is
  refused after the claim keeps the park instead of finishing the thread as failed.
- **The `0007_thread_run_prior` migration** adds the four `prior_` columns of
  `StoredThreadRun` that `release` restores from. A claim taken before it cannot be
  released; `release` answers `False` and the run finishes as before.
- **`HeadlessFiring.inbox_mark`: the inbox mark taken at enqueue crosses the queue.** An
  optional `int | None`, `None` by default, so a producer that sets none and a firing
  serialised before the field existed stay valid. A worker that wakes the thread after the
  run reads it, so mail enqueued before pickup is not lost below the mark the worker takes.
  `run_headless` does not pass it to the runner.
- **`InvalidSkillError.field`: which field broke the rule.** It is `name`, `description`
  or `body` (from a `SKILL.md` also `user_invocable` or `model_invocable`), and `None`
  when no one field is at fault. It is a keyword-only argument that defaults to `None`,
  so code that builds or catches the error today keeps working.

## [0.22.0] — 2026-11-18

### Added

- **`authoring_toolset(policy, request, *, agent_id, guard)`: the agent writes the
  caller's routines.** It offers `list_routines`, `create_routine`, `update_routine` and
  `pause_routine`. Every write asks the user first with a card (`x-confirm` in the call's
  deferred metadata) naming the principal, the agent, the prompt, the schedule and
  timezone, and every pre-approved tool, a destructive one marked as such. The tool raises
  `ApprovalRequired` itself, so neither the guard's `exempt` nor its `require_approval`
  changes the card, and an approval that edits the arguments writes nothing until a fresh
  card. A routine
  always runs as the caller on `agent_id`; an update or a pause reaches only the caller's
  own routines, whatever the policy shows, and still asks `can_write`. Granted names are
  pinned against the run's own tools, client tools and the four authoring tools left out.
- **`pause_routine(policy, request, routine)` and `list_routines(policy, request)`.** A
  pause disables the routine and clears `next_fire_at`, keeping its grant, asking
  `can_write` of the row as stored and of the result. The listing is the visible routines
  whose principal is the caller.
- **`ROUTINE_AUTHORING_TOOLS`**, the four names.

### Changed

- **`typing-extensions>=4.14.1` is declared.** The authoring tools' schedule arguments are
  `typing_extensions.TypedDict`, which pydantic requires below Python 3.12; the floor is
  the one pydantic 2.12 requires.
- **A routine's firing hides all four authoring tools**, `pause_routine` and
  `list_routines` as well as `create_routine` and `update_routine`.
- **`pause_routine` joins `NEVER_AUTO_APPROVED`**, so neither `GrantedApprovals` nor
  `ReviewedApprovals` approves it.
- **`ToolGuard` and `ChildLineage` never flip a tool marked with the new
  `SELF_GATED_METADATA_KEY`**, which raises its own approval with a card built from the
  call; `ToolGuard.requires_approval` answers `True` for it, whatever `exempt` says.
- **Upgrade django-ag-ui to 0.81.0 with child sessions.** With django-ag-ui 0.80.0, a
  child session started on 0.21.0 or later runs unbounded (no `ChildLineage`, no
  `ChildReport`, no spend budgets), because 0.80.0 composes a child's bounds only on
  later runs; django-ag-ui 0.81.0 composes them on every run and floors
  django-spec-agents at 0.21.0. 0.80.0 is not yanked: upgrade django-ag-ui to 0.81.0.

## [0.21.0] — 2026-11-18

### Added

- **`check_task(thread_id)` on `ChildSessionsToolset`: where one child stands now,
  without waiting for its report.** It keeps upstream `TaskControl`'s name and returns
  the child's `ChildSession`: its status, what it waits on, and the new
  `ChildSession.reason`, why its last run ended early (`timed_out`, `error` or
  `interrupted`), which `DefaultChildSessionIndex` fills from the run store. A child's
  history is not read while it runs, as upstream's `check_task` shows only the status
  of a durable task. A thread that is not this conversation's child is refused.
- **`run_agent_spec(model, runner, *, timeout)`: the kernel spec a routine's firing runs.**
  It takes the sweep's `{"routine_id", "thread_id"}` (`RoutineFiring`), runs the routine's
  prompt on its agent as its principal into that thread through the `HeadlessRunner`,
  within the required `timeout`, and presents the `RunStop` at the run's first stop, so a
  parked firing ends `SUCCEEDED` with outcome `waiting`. Its permission check refuses a
  missing routine, a caller who is not the routine's principal and a routine the policy's
  `can_run` refuses, at enqueue and on the worker. The run approves the routine's
  pre-approved tools in the run through `GrantedApprovals`, marked `routine:<pk>`, leaving
  the kernel's authorization in place; records the grant on its first request under
  `ROUTINE_GRANT_KEY`; and offers no `create_routine` or `update_routine`. It declares
  `atomic=False` and `idempotent=False`. It needs the `[specs]` extra, so it is imported
  from `django_spec_agents.routines.run_agent_spec`.
- **`DrainInbound` and `wake_thread`: a thread's inbound messages reach its model.**
  `DrainInbound(queue, agent_id)`, composed into a mount's runs, reads the run's thread's
  inbound queue at each model request and hands the messages to the model: a child's
  report as the `<task_output>` text it framed, a child's question as `<task_question>`
  data naming the asking thread, and a parent's answer or steering as plain words. A
  message that lands after the last request gets one more request before the run ends;
  one that lands as the run parks waits for the resume. A message is acked once
  the model request carrying it is answered; one taken by a run that fails goes to the
  next run when the failed run releases the inbox, and one taken by a run that dies once
  its claim's lease lapses. `wake_thread(thread, ...)` starts one headless run on an idle
  thread whose queue holds messages, and starts nothing on a running thread (the run
  reads them, or the runner's wake after the run ends does) or a waiting one (its resume
  does), so a second run never takes the thread. A thread parked on a question with an
  `ANSWER` queued is the exception: it starts the resume, with `answers=` mapping the
  waiting call's id to the oldest answer's text. It acks that answer before the start, so
  the resumed run does not read it again, and starts nothing when another wake already
  took it; a start that fails enqueues the answer again. Given
  `conversations=`, it wakes a child's thread with the `parent` and `lineage` its
  conversation stores, so a steered idle child runs within its bounds; it never passes
  the runner `capabilities`.
- **`WakingInboundQueue`: every message wakes its thread.** It wraps an `InboundQueue`
  and calls `wake_thread` after each `enqueue`, so a child's report or question wakes an
  idle parent, and `message_task` or `answer_task` to a settled child wakes it, as
  upstream's `message_task` resumes a finished task; the woken run's prompt is the wake
  line and `DrainInbound` delivers the message beside it. A message enqueued after a
  running thread's last read waits for the runner's wake once that run ends.
  `conversations` maps an agent id to the store its mount reads, so a child wakes within
  its stored lineage. A wake that fails is logged and the message stays queued.
- **`answers=` on `HeadlessRunner.start` and `run_to_first_stop`, and
  `HeadlessFiring.answers`: a headless run resumes a thread parked on a question.** The
  keyword maps each waiting call's `tool_call_id` to its answer's text, and is optional,
  defaulting to `None`. A runner must honour it: given `answers`, it resumes the thread's
  stored history with `DeferredToolResults(calls=answers)` and sends no new user message,
  since pydantic-ai refuses a new prompt while the history holds the unanswered call.
  `HeadlessFiring.answers` crosses a queue as JSON, and `run_headless` and `wake_thread`
  pass `answers` only when they have one, so a runner without the keyword still serves
  every other run; one without it raises on a resume `wake_thread` starts, and the answer
  is queued again. Since a message can land after a run's last read, and an answer before
  the asking run parks, a runner calls `wake_thread` once after each `RunStore.finish`.
  django-ag-ui's runner follows in its next release.
- **`user_joined=` on `child_lineage_for` and `ChildReport`: a parent learns that the
  user joined its child's session.** With `user_joined=True`, the child's report ends its
  framed body with a line telling the parent that the user joined the session, so its
  result may reflect the user's direction. It defaults to `False`; the transport sets it
  for a browser run on a child's thread.
- **`ReservedSkillNames`: a policy can keep a stored skill from taking a code-registered
  skill's name.** A `SkillPolicy` that also defines `reserved_names(request)` has
  `create_skill`, `import_skill_md` and a rename through `update_skill` raise
  `InvalidSkillError` for a reserved name, so the `create_skill` tool asks the model to
  retry and an editor endpoint refuses it the same way. The hook is optional: a policy
  without it reserves nothing and still type-checks and passes the system checks. A skill
  already holding a name reserved since it was stored can still be edited.
- **A durable claim on a thread's inbox: one run holds it at a time.** `DrainInbound`
  takes the thread's inbound queue under its pydantic-ai `run_id` at each model request,
  renewing its claim for `lease` (five minutes by default), and releases it when the run
  ends, parks or fails. A second run on the thread takes nothing while the claim is live,
  and a run sees each message once. Because the claim lives in the queue rather than in
  the run store, a queued run that a worker takes up later holds it like any other run,
  and takes what arrived while it waited; and two threads with one thread id in two
  scopes each have their own inbox. A claim whose run died is taken over once its lease
  lapses, with the messages that run took and never acked. `DefaultInboundQueue` keeps
  the claim in the new `StoredInboxClaim` model and takes a `clock=`.

### Changed

- **Breaking: `InboundQueue` gains `take(thread, run_id, *, request, lease)` and
  `release(thread, run_id, *, request)`.** `take` claims or renews the thread's inbox for
  the run and marks and returns the messages it has not taken yet, or nothing while
  another run's claim is live; `release` drops the claim and untakes the run's unacked
  messages. `pending` and `ack` are unchanged. A custom queue must implement both to
  satisfy the protocol, and a `ModelInboundQueue` subclass must implement `_take` and
  `_release`. `WakingInboundQueue` passes both through without waking anything.
- **Migration `0006_inbox_claim`** adds the `StoredInboxClaim` table and a nullable
  `taken_by` column on `StoredInboundMessage`. Run `migrate`. `InboundMessage` gains
  `taken_by`, the run holding it, and `wake_thread` starts nothing for messages a run
  holds, so a run that died holding them does not set off runs that take nothing.
- **A `HeadlessRunner` composes a child's capabilities from `lineage` on every run of
  its thread, the first included.** `ChildSessionsToolset.start_session` now passes the
  runner `lineage=` alone and no `capabilities`: capabilities cannot cross a queue, so a
  queued runner (django-ag-ui 0.80.0's `AGUIHeadlessRunner`) refused every child start.
  The toolset still builds the spend budgets to refuse an exhausted start before it
  starts. A runner that called `child_lineage_for` only on later runs must call it on
  the first as well, or a child's first run has none of its parent's bounds, gates,
  budgets or report. django-ag-ui 0.80.0's in-process runner is one: paired with this
  release, a child it starts in process, and every child `wake_thread` wakes, runs on its
  mount's full tools with no budgets and never reports. django-ag-ui 0.81.0 fixes it: it
  composes on every run, honours `answers=` and `user_joined`, wakes a thread after each
  `RunStore.finish`, and requires this release; upgrade the two together.

## [0.20.1] — 2026-11-18

A patch release: a child's report reaches its parent under `pydantic-ai-harness` 0.70,
and a queued headless run can adopt the claim its caller made.

### Added

- **`HeadlessFiring.run_id` and `run_to_first_stop(..., run_id=...)`: a queued run adopts
  the claim its caller made.** The `HeadlessRunner` protocol's `run_to_first_stop` takes
  `run_id: str | None = None`, the run already claimed under that id, and the
  `run_headless` spec passes a firing's `run_id` through, so a host that claims a thread
  before it enqueues the start can have its worker take that claim up. The spec passes it
  only when the firing carries one, so a runner without the parameter still serves
  firings that carry none. A firing with `run_id` was refused as `InvalidArguments`.

### Fixed

- **A child's report reaches its parent under `pydantic-ai-harness` 0.70.** 0.70 returns
  `DelegationTask.report()` as a `TaskOutputPart` whose content is the child's output
  unescaped, so `ChildReport` failed on every report, logged it and sent nothing.
  `report_frame` now renders the `<task_output>` frame itself with
  `pydantic_ai.framing.wrap` on both harness versions, so the queued text keeps the
  escaping: the output cannot close its own frame, forge a `<task_question>` or open a
  `<system>` frame. The lock
  moves to harness 0.70 and pydantic-ai-slim 2.70.

## [0.20.0] — 2026-11-17

A minor release with two floors moved, one protocol change and one migration: child
sessions a parent agent starts, lists, messages, answers and cancels, with their bounds
kept across later runs and a report when each settles.

### Added

- **`ChildSessionsToolset`: tools to start, list, message, answer and cancel child
  sessions.** Needs the `[harness]` extra, and building the toolset without it raises
  `ImportError`. `start_session` starts a child on another agent through a
  `HeadlessRunner`, running as the parent's user, and returns a `ChildSessionReceipt`
  naming the child's `agent_id` and `thread_id` as its tool result. `list_tasks`,
  `message_task`, `answer_task` and `cancel_task` keep upstream `TaskControl`'s names,
  so a mount carrying both is refused. A child sees only the tools its parent had, through
  the `ChildLineage` capability, a tool its parent gated stays gated, and it parks as
  `waiting` on a gated call or on `ask_parent`. A run with no signed-in user cannot start
  one. `ChildSessionLimits` refuses a start past a depth of 2, a fourth live
  child of one thread or an eleventh of one user, and puts a required deadline on each
  child run. `ChildSessionSpend` adds a `SpendLimits` budget over the root thread's tree
  and a per-user day budget (`[harness]`). The `ChildSessionIndex` protocol answers which
  children a thread has and how many are live. `report_frame` frames a settled child's
  output as upstream's `<task_output>`. See [Child sessions](https://artui.github.io/django-spec-agents/child-sessions/).
- **`DefaultChildSessionIndex`: the store app's `ChildSessionIndex`.** It reads
  `StoredConversation`'s parent columns and a `RunStore`, scoped to the owner: a
  parent's children in any scope, oldest first, and how many of the owner's children are
  running or waiting. No migration.
- **A child's bounds survive a later run of its thread.** `start_session` hands the
  runner a `ChildLineageRecord` (the root, the depth, the parent's tools and the ones it
  gated), which `Conversation.lineage` carries and `DefaultConversationStore` keeps,
  leaving it alone on a save that names none, as it does `parent`.
  `child_lineage_for(conversation, agent_id=, owner=, queue=, spend=)` rebuilds the
  capabilities `start_session` gave the first run, for a transport to compose on a user
  turn, a resume or a wake.
  **Migrate step:** `0005_child_lineage` adds the nullable `lineage` column to
  `StoredConversation`; run `migrate`.
- **`ChildReport`: a settled child reports to its parent.** Composed into every child
  run, it enqueues a `REPORT` on the parent's inbound queue when the run ends with
  output (`ok`), at a usage or spend limit (`budget`), past its deadline (`timeout`) or
  with an error (`failed`). A run that parks, or that is cancelled before its deadline,
  sends nothing. A report that cannot be sent is logged and never replaces the run's own
  result or error.

### Changed

- **Floors: `pydantic-ai-slim>=2.69`, `pydantic-ai-harness>=0.69`.** The `[harness]` extra
  takes pydantic-ai-harness 0.69, the first whose modules are named `spend_limits` and
  `sub_agents`, which the child sessions import. Harness pins slim exactly, so the base
  install and every provider extra take pydantic-ai-slim 2.69 with it.
- **`HeadlessRunner` takes the parent as a `ThreadRef`, and the child's lineage.**
  `start` and `run_to_first_stop` take `parent: ThreadRef | None` in place of
  `str | None`, so a child run on another agent keeps its parent's scope, and a new
  `lineage: ChildLineageRecord | None` for the runner to save beside it.
  `ChildSessionsToolset` passes its own thread with its agent id. A transport's runner
  changes its signature to match; django-ag-ui's `AGUIHeadlessRunner` follows.
  `HeadlessFiring.parent` changes with it, so the `run_headless` spec's `parent`
  argument is now an object, `{"thread_id": ..., "scope": ...}`, where it was a string,
  and the spec takes a `lineage` object (`{"root": ..., "depth": ..., "tools": [...],
  "gated": [...]}`) that it passes to the runner, so a child queued through
  `FiringQueue` keeps its parent's bounds on later runs too.

## [0.19.0] — 2026-11-17

### Added

- **In-run answers to a gated call, with who answered on the record.** Two answerers on
  pydantic-ai's `handle_deferred_tool_calls` approve a gated call in the run it was made
  in, so it runs without parking. `GrantedApprovals(names, answered_by)` approves a fixed
  grant, such as a routine's pre-approved tools marked `routine:<id>`. `ReviewedApprovals`,
  composed from the new `AgentConfig.approval_reviewer` (`ApprovalReviewerConfig`: `model`,
  `question`, and `tools`, a name list or `"all"`), wraps pydantic-ai-harness's
  `ApprovalReviewer` (the `[harness]` extra): a reviewer's `no` runs the call marked
  `reviewer:<model>`, while `yes`, `unsure` or a failed review parks it as before. A grant
  answers first whatever the list order. `NEVER_AUTO_APPROVED` (`create_routine`,
  `update_routine` and the four skill-authoring tools) is never answered in the run, under
  a list, `"all"` or a grant. Each answerer sets `DeferredToolResults.answered_by` and the
  call's `answered_by` metadata; `build_agent` now always composes `AnsweredByMetadata`,
  which copies the mark onto `ToolReturnPart.metadata`, merged into a tool's own dict
  metadata. `AuditEvent` gains `answered_by`, last and defaulting to `None`, and
  `LoggingAuditLogger` writes it. A reviewer departs from the rule that a person approves
  every destructive call; `docs/policy.md` says where.
- **`build_run_waiting` reads a parked call's kind from upstream.** `RunWaiting.kind` is
  typed as pydantic-ai's `DeferredToolKind` (`approval`, `question` or `external`), and
  `build_run_waiting(requests, tool_call_id, summary=, destructive=)` builds the record a
  transport stores when a run parks, with `kind` read from `requests.kind(tool_call_id)`.
  The stored values are unchanged, so a row written before loads as it did.
- **The `[mcp]` bridge carries MCP Apps views.** `MCPToolset` keeps each tool's `_meta` on its
  definition (under the `"meta"` metadata key, as pydantic-ai's own `MCPToolset` does) and
  leaves a tool whose `_meta.ui.visibility` is a list without `"model"` out of `get_tools`,
  and out of the names a retry offers. A call to a tool with `_meta.ui.resourceUri` returns
  `ToolReturn(return_value=<the value as before>, metadata={"mcp_app": {...}})`, the record
  pydantic-ai's AG-UI and Vercel adapters turn into the `mcp-apps` activity, with
  `resource_uri`, `tool_input`, `result` (the wire result) and `toolset_id` `"mcp"`.
  `call_tool_for_app(name, arguments)` and `read_resource_for_app(uri)` take pydantic-ai's
  signatures and act as the request's user, the first refusing with `-32602` a tool whose
  visibility omits `"app"`. Both return django-spec-mcp's `JsonRpcError` for a protocol
  fault rather than raising pydantic-ai's `MCPError`, which needs the `mcp` package the
  `[mcp]` extra does not install.
- **Routines fire on schedule: `due_routines` and the `run_due_routines` command.** A
  routine model opts in by returning a `RoutineSweep` (its `FiringQueue`, the firing
  spec's name, an optional grace) from the new `AbstractRoutine.routine_sweep()`
  classmethod, which defaults to `None`, so no model is swept until it does. The project
  schedules the command; the package ships no beat entry. A sweep claims the due rows with
  `select_for_update(skip_locked=True)` and moves each to its next firing in the
  transaction that enqueues it, so overlapping sweeps fire a routine once on a database
  that honours the lock. It enqueues the firing spec as the routine's principal with
  `{"routine_id": <pk>, "thread_id": <id>}`, a fresh thread per firing, and keeps the
  thread as `last_thread_id` and the run id as `last_run_id`. A lapsed last firing, or a
  principal the policy's `can_run` refuses, pauses the routine with its reason; a firing
  still pending skips this one, and so does one whose thread the host's new
  `AbstractRoutine.thread_waits(thread_id, principal)` classmethod says still waits (the
  default, `False`, never skips); a firing missed by more than its grace (default one
  schedule period) is skipped and logged rather than run late, and `next_fire_at` always
  lands on the first firing after now. `due_routines` returns a `SweepResult` of what it
  fired, missed, skipped, paused and failed.
  **Migrate step:** `AbstractRoutine` gains a nullable `last_thread_id`, so a project that
  subclasses it runs `makemigrations` and `migrate` for its routine model.

### Changed

- **Floors: `pydantic-ai-slim>=2.68`, `pydantic-ai-harness>=0.68`, `django-spec-mcp>=0.14.0`.**
  The base install and every provider extra take pydantic-ai-slim 2.68, the first with
  `DeferredToolRequests.kind()` and `DeferredToolResults.answered_by`; the `[harness]`
  extra moves with it, since harness pins slim exactly. The `[mcp]` extra takes
  django-spec-mcp 0.14.0, the first with `aread_resource`.

## [0.18.0] — 2026-11-17

A minor release with no floor moved and one migration: child sessions get a parent link on
a thread and a durable inbound queue, stored skills reach the agent as deferred
capabilities with gated authoring tools, and a headless run can be queued to a worker
through `FiringQueue` and the `run_headless` spec. A project using the store app runs
`migrate` for `0004_child_sessions`.

### Added

- **Child sessions: a parent link on a thread and a durable inbound queue.** `Conversation`
  and `ConversationMeta` gain an optional `parent`, a `ThreadRef` of `(thread_id, scope)`:
  the thread that started this one as a child session, with the agent id or
  `ScopedConversationStore` scope it lives in (`None` for an unscoped store), so a child
  under one agent names a parent under another. Both fields default to `None` and come
  last, so a store written before them still constructs both and still satisfies
  `ConversationStore`. `DefaultConversationStore` keeps the link in two new columns, writes
  it when a save names one and leaves it alone when a save does not, so a later turn typed
  in the child keeps it. `InboundQueue` is a durable per-thread queue of reports,
  questions, answers and steering (`InboundKind`), its own protocol so `ConversationStore`
  gains no method: `enqueue`, then `pending(thread, after=, limit=)` reads without removing
  and `ack(thread, ids)` removes exactly the ids it is given, so delivery is at least once.
  Ids are allocated at insert and seen at commit, so `pending(after=n)` used as a cursor can
  miss one that becomes visible behind it; a reader that must see everything calls `pending`
  without `after` and acks what it read. Messages are addressed
  by `ThreadRef` and owner-scoped; an anonymous request is refused unless
  `allow_anonymous`. `ModelInboundQueue` is the sync base for a queue over your own model
  and `DefaultInboundQueue` the reference one over `StoredInboundMessage`. `ThreadRef`,
  `InboundQueue`, `InboundMessage`, `InboundKind` and `ModelInboundQueue` are exported from
  the root. A project using the store app runs `migrate`: `0004_child_sessions` adds the
  two parent columns to `StoredConversation` and the `StoredInboundMessage` table.
- **Stored skills reach the agent: `StoredSkills` and `build_skill_tools`**, in
  `django_spec_agents.skills`. `StoredSkills(policy, request)` goes in a run's
  `capabilities=`. On every run it reads the caller's visible skills through the policy
  and offers each enabled, model-invocable one as a deferred capability whose id is its
  name. A skill written between two runs is therefore live on the next run, and the model
  sees only the name and description until it calls `load_capability`. A loaded skill adds
  instructions only: no tool and no permission. The tool guard, the approval policy and
  the policy's `can_write` apply whatever its body says. `authoring=True` adds the five
  tools `build_skill_tools(policy, request)` returns. `list_skills` returns no bodies.
  `create_skill`, `update_skill`, `disable_skill` and `enable_skill` carry the destructive
  marker, so with `ToolGuardConfig(enabled=True)`, which `authoring=True` should go with
  (it is off by default, and the writes then run at once), `ToolGuard` defers them for
  approval with the body on the card. A broken draft goes back to the model to retry, and
  a refused write, or a create or an enable at the cap, is reported as text. It also
  adds a bundled `create-skill` skill that interviews the user and saves the draft with
  `create_skill`. A visible stored skill named `create-skill` shadows it.
  `enable_skill(policy, request, skill)` turns a disabled skill back on, mirroring
  `disable_skill`: `can_write` is asked of the row and the result, a refusal changes
  nothing, and like `create_skill` it refuses a caller who already sees
  `MAX_VISIBLE_SKILLS` enabled skills with `SkillLimitError`, an `InvalidSkillError`.
- **`FiringQueue` and the `run_headless` spec: a headless run whose owner lives in a
  worker.** `FiringQueue` is the seam a host fills from its task queue, such as
  django-spec-tasks' `enqueue` and `state_of`: `enqueue(spec_name, params, *, actor)`
  checks the call and returns the run's id, and `state(run_id)` answers a `FiringState`,
  `pending`, `lapsed` (its worker died, or its principal lost the right) or `finished`.
  `run_headless(runner, permissions=...)`, in `django_spec_agents.headless.run_headless`
  and needing the `[specs]` extra, builds the kernel spec a worker runs: its body is
  `HeadlessRunner.run_to_first_stop` with the arguments of a `HeadlessFiring` (no
  `capabilities`, which cannot cross a queue), and it presents the `RunStop`. It declares
  `atomic=False`, so no transaction spans the agent run, and `idempotent=False`, so a
  worker that dies mid-run is not run again: the run's lease lapses, its thread reads
  `failed` with reason `interrupted`, and the queue reports the firing `lapsed`. The
  Running from a worker page shows the django-spec-tasks adapter. `FiringQueue`,
  `FiringState` and `HeadlessFiring` are exported from the root; `run_headless` is not.

## [0.17.0] — 2026-11-16

A minor release with no floor moved and no migration: routines, a stored prompt for one
agent run on a schedule as the user who created it, land as an abstract model, a policy,
a schedule vocabulary and the functions that write them. Nothing fires a routine yet. A
host that subclasses `AbstractRoutine` adds `django_spec_agents` to `INSTALLED_APPS` for
its startup check.

### Added

- **Routines: `AbstractRoutine`, `RoutinePolicy`, the schedule vocabulary and
  `next_fire_at`**, in `django_spec_agents.routines`. A routine is a stored prompt for one
  agent, a schedule, a timezone and its principal, always the user who created it. A
  consumer subclasses the abstract model with its tenant relation, and its
  `routine_policy()` returns the `RoutinePolicy` (`visible`, `can_write`, `can_run`,
  `new_routine`), which the consumer's code passes to every function; no setting names the
  model. A schedule is `WeeklySchedule` (weekdays at a wall time) or `IntervalSchedule`
  (every N hours, from `MIN_ROUTINE_INTERVAL` to `MAX_ROUTINE_INTERVAL`), with no cron
  strings; `next_fire_at` reads it with `zoneinfo`, shifting a time a DST change skips and
  firing a repeated one once. `create_routine` and `update_routine` ask `can_write`,
  `create_routine` caps a user at `MAX_ROUTINES_PER_USER` routines, and an update never
  moves the principal. `pin_preapproved_tools` records each granted tool's
  `ToolGuard.requires_approval` answer at grant time, an edit for the same agent keeps it,
  every write checks each name against the agent's tools, and `preapproved_exempt` exempts
  only the tools gated when granted. The opt-in app's check walks the app registry and
  fails with `django_spec_agents.E002` for every installed `AbstractRoutine` subclass
  whose `routine_policy()` returns `None`. No concrete model ships. A new docs page covers
  them: Routines.

## [0.16.0] — 2026-11-16

A minor release that moves floors and adds a migration. pydantic-ai-slim floors at 2.66
for its security fixes, and the `[harness]` extra at pydantic-ai-harness 0.66. Migration
`0003_run_store` in `django_spec_agents.contrib.store` adds the run store's tables, so run
`migrate` after upgrading. The skills app is opt-in: add `django_spec_agents` to
`INSTALLED_APPS` for its startup checks.

### Added

- **A slow model double for run deadlines.** `django_spec_agents.testing.slow_model(delay,
  chunks)` answers after `delay` seconds; streamed, every chunk but the last arrives
  before the wait, so a run past its `timeout=` ends with `RunTimedOut` and keeps them as
  its partial answer, as a stalled provider stream does. A new docs page, Timeouts and
  caching, covers a run's `timeout=`, `RunContext.deadline`, `request_timeout` and
  `max_retries`, and the `cache` setting; tests hold that the capabilities `build_agent`
  composes neither turn a deadline into a failed tool call nor perturb the cached prefix.
- **A run's status and event log have a store of their own.** `RunStore`, exported
  from `django_spec_agents`, is a new protocol for runs that outlive their request:
  per thread a status (`idle`, `running`, `waiting`, `failed`), the reason a run ended
  badly (`error`, `timed_out`, `interrupted`), what a parked run waits on
  (`RunWaiting`), the active run and a lease, a cancel request and `last_read_at`;
  per run a numbered, append-only log of opaque JSON events. `claim` takes a thread's
  `active_run_id` in one conditional update, and a second claim loses with the
  holder's id; a run whose lease has lapsed reads as `failed` with reason
  `interrupted`, and can no longer renew, append or finish. Run ids are single-use per
  owner: a resumed or retried run claims a fresh id, and `claim` refuses a used one
  with `RunIdReusedError`, writing nothing. The transcript stays in
  the `ConversationStore`, which gains no method. `DefaultRunStore`, in
  `django_spec_agents.contrib.store.default_run_store`, implements it over three new
  models (migration `0003_run_store`); `prune()` deletes logs `log_retention` after
  their run ended, a day by default.
- **`HeadlessRunner`**, a protocol a transport implements to start an agent run on
  the server with no browser: `start` returns once the run has claimed its thread,
  `run_to_first_stop` waits until it ends or parks (a `RunStop`), and `cancel`
  records a cancel. The principal is an authenticated user, whose `pk` is the run's
  owner. `start` and `run_to_first_stop` require `timeout=`, the run's deadline in
  seconds; a run past it ends `RunOutcome.TIMED_OUT`, its partial kept.
- **`ToolGuard.requires_approval(tool_def)`** is public: the guard's precedence
  (`exempt`, then `require_approval`, then a registry `@tool(destructive=True)`, then
  a mutation the definition declares) for any tool definition, whatever its `kind`.
- **User skills: `AbstractSkill`, `SkillPolicy` and the functions over them**, in
  `django_spec_agents.skills`. A consumer subclasses the abstract model with its tenant
  relation, and its `skill_policy()` classmethod returns the `SkillPolicy`, which
  decides what the caller sees, in precedence order, and where a create may write. `list_visible_skills` and `resolve_skill` let a personal skill shadow
  a company one of the same name. `create_skill`, `update_skill` and `disable_skill` ask
  `can_write` and raise `SkillWriteRefusedError` when the policy refuses. Names are
  kebab-case, and caps hold on description and body. `list_visible_skills` stops at
  `MAX_VISIBLE_SKILLS` in the policy's order, and a create is refused once the caller
  already sees that many.
  `export_skill_md` and `import_skill_md` round-trip a skill through a `SKILL.md` that
  the harness's `Skills` loads to the same fields. No concrete model ships, and no
  default policy. A new docs page covers them: User skills.
- **An opt-in `django_spec_agents` app whose system check refuses a skill model with no
  policy.** No setting names the model: callers pass its policy to every function. A
  project that adds the app to `INSTALLED_APPS` fails `check` with
  `django_spec_agents.E001` for each installed `AbstractSkill` subclass whose
  `skill_policy()` returns `None`. The app has no models, and its label does not clash
  with the store's. A project that leaves it out sees no change.

### Changed

- **pydantic-ai-slim's floor is 2.66, and the `[harness]` extra's is
  pydantic-ai-harness 0.66.** pydantic-ai 2.66.0 fixes GHSA-r879-rxgj-3g75,
  GHSA-4cj4-hgwf-4hc4 and GHSA-7494-925c-rrxv, so installers can no longer resolve an
  affected release. Harness 0.N pins pydantic-ai-slim 2.N, so the base requirement, the
  `anthropic`, `openai` and `google` extras and `[harness]` move together; the harness
  floor also guarantees a `CodeMode` that defaults to `dynamic_catalog=True` (first in
  0.63), which keeps the prompt cache warm across tool discoveries. No code path in the
  package reads a 2.66 symbol.

## [0.15.0] — 2026-11-15

A minor release with no floor moved and no migration: a transport can refuse an
id too long for a default store before it starts the run that would write it.

### Added

- **A store's ids can be refused before a run starts.** `preflight_identifiers(store,
  **ids)`, exported from `django_spec_agents`, calls the store's `check_identifiers`
  method when it has one and does nothing otherwise. `DefaultConversationStore`
  (`thread_id`), `DefaultStepStore` (`run_id`, `conversation_id`, `parent_run_id`,
  `tool_call_id`) and `DefaultMemoryStore` (`operation_id`) gain the method: it raises
  `IdentifierTooLongError` for an id longer than its column, from the column widths
  alone, with no query and no write. A transport can call it before a stream opens,
  so an over-long `threadId` or `runId` is a bad request rather than an error mid-run.
  The method is on no protocol, so a custom store without it is still a
  `ConversationStore` or `MemoryStore`, and is preflighted as a no-op.
  `ScopedConversationStore` forwards the check, its prefix applied to `thread_id`,
  only when the store it wraps has it.
- **`IdentifierTooLongError` says what it refused.** It carries `field`, `length` and
  `limit`, which the default stores set and which are `None` when the raiser does
  not. `ScopedConversationStore` uses them to report a refused `thread_id`, in the
  preflight and in `save`, at the length the client sent and against the room its
  prefix leaves, where it used to count the stored key.

## [0.14.0] — 2026-11-14

The floor on `django-service-specs` rises to 0.33.0, so a minor release. A spec
tool's file is read into the model's turn, and the store refuses an over-long id
before the write and lifts its descriptive columns to `TextField`, in a new
migration to run.

### Added

- **A spec tool reads a file result to the model.** A spec presenting a
  `FileResult` through the kernel's `FilePresenter` is answered as
  `read_attachment` answers an attachment: a textual type within
  `AttachmentInlineConfig`'s `max_bytes` is its text, a type in its
  `media_types` within the limit is attached to the tool result as file content,
  and anything else is a one-line note giving the name, type and size. The
  default config's limits apply; a file is read no further than the limit, and
  one of a type the model cannot read is closed unread. A file spec the kernel's
  `file_output` refuses is refused when the toolset is built, naming the tool.
  `read_attachment`'s answers are unchanged: the two share the helpers that
  decide and word an answer.
- **A `many` tool serves a spec that names its collection.** A `many` spec with a
  `collection_selector_spec`, which django-service-specs 0.33.0 allows, has the
  selector's `reads` advertised beside the list and passed to dispatch, and the
  service receives `collection`. Tests and the guide pin it. The toolset needed no
  change, because it reads the kernel's caller schema.
- **The default stores refuse an id too long for its column before they write.**
  `owner_id`, `thread_id`, `conversation_id`, `run_id`, `parent_run_id`,
  `tool_call_id` and `operation_id` stay `CharField(max_length=255)`, since they sit
  in unique constraints and indexes. `DefaultConversationStore`,
  `DefaultAttachmentStore`, `DefaultStepStore` and `DefaultMemoryStore` now raise
  `IdentifierTooLongError`, a `ValueError` exported from `django_spec_agents`, which
  names the field and its limit. The limit is read from the model field. PostgreSQL
  used to raise `DataError` mid-run instead, and SQLite stored the value. A read
  with an over-long id finds nothing.

### Changed

- **`max_result_bytes` measures a file by its bytes.** A file's text is measured
  by its UTF-8 length and attached bytes by their length, not by the JSON repr
  of the result. Every other result is measured as before.
- **The floor on `django-service-specs` rises to 0.33.0**, the release that ships
  `FileResult`.
- **The store's descriptive columns are `TextField`s.** `StoredAttachment.name` and
  `.mime`, `agent_name` on `StoredRun`, `StoredStepEvent` and `StoredSnapshot`,
  `tool_name` on `StoredStepEvent` and `StoredToolEffect`,
  `StoredToolEffect.idempotency_key` and `StoredMemoryOperation.fingerprint` take
  any length. A new migration, `0002_text_columns`, alters them; run `migrate`.
- **The API reference's docstrings are restored.** The long docstrings that the
  comment-budget cut to one line are back on the classes and functions the
  reference pages render.
- **The guide pages say what the code does where they were wrong or silent.** The
  storage page's erasure example now passes the owner id the memory is filed under
  (`u-42`, not `42`) and explains which id fits which mode, and its step persistence
  section says what a snapshot's state means for a resume. The integrations page
  drops the request that `build_spec_capability` never took and says that a spec
  without `permissions` is refused. The tools page says `ToolRegistry.call` refuses
  an async tool, and the testing page counts three doubles.

## [0.13.0] — 2026-11-09

The floor on `django-service-specs` rises to 0.31.0, so a minor release. Nothing
the toolset serves changes but the schema of a labelled filter, which the kernel
now writes.

### Changed

- **A labelled filter's choices, an `OrderingFilter`'s among them, carry their
  labels into the tool's schema.** The kernel writes a labelled choice filter as
  `anyOf` of `const` and `title` where it wrote an `enum`, so the schema carries
  `{"const": "-created", "title": "Created (descending)"}` for each value the
  model may send. What a provider passes on varies: pydantic-ai's OpenAI
  transformer drops the titles and Google's turns the choices back into an
  `enum`. The values, and the `ModelRetry` for one outside them, are unchanged. A
  project asserting the old `enum` on a tool's schema changes its assertion.
- **The moving guide says what a view `call_seeds` returns owes a permission
  reading a route capture.** django-spec-rest's `DRFPermissionCheck` fills
  `view.kwargs` only on the view it builds when the call carries none, with the
  call's arguments its `route_reads` names. A returned view whose `kwargs` the
  override left empty holds no capture, so a class reading one refuses or raises
  `KeyError`. The answer is to return no view and name the capture in
  `route_reads`, at the price of a role `action` the view set.

### Fixed

- **A tool whose condition reads a seed that reads the call is listed.** The
  listing built each conditioned tool's pool without the call's context, so a
  registered seed declaring `call_context` or `request` failed to bind there with
  `TypeError`, and `get_tools` failed for the whole run, while the call itself
  answered. The pool is now the kernel's `seeded_pool`, under the context the
  call is built with.

## [0.12.0] — 2026-11-09

A tool's schema is built under the agent's stamp, so a field a Validator declares
to the agent transport is offered. The floor on `django-service-specs` rises to
0.30.0, so a minor release.

### Changed

- **A tool's schema is built under the agent's stamp, so a field a Validator
  declares to the `"agent"` transport is offered and required.** The schema
  passes `build_call_context(AGENT_TRANSPORT)` to the kernel's
  `spec_caller_input_schema`, once, when the toolset is constructed. A required
  field declared only to the agent was accepted when sent and never advertised,
  so every call the model made from the schema was refused for leaving it out. A
  field declared only to another transport is not offered, and a Validator that
  never opted in is described as before. A seed-named field the schema offers and
  the call's declaration drops is answered by the seed, as any seed-named argument
  is, and the model's value is dropped.
- **A field keyed on the run stays unoffered**, on its `request` or another entry
  of `deps.call_context`, since no run is in hand when the schema is built. A
  call sending it is still served, and the quickstart says what such a field
  should do instead.
- **A Validator declaring `call_context` is now read under the stamp when the
  toolset is built, so it guards `request`.** Reading
  `call_context["request"].user` past a `None` check passed and now raises there,
  its own error with a note naming the tool. A field declared only when handed
  `None` is no longer offered. A clash declared only to the agent is refused at
  the same point with `ImproperlyConfigured` naming the tool.
- **The `[specs]` extra and the dev group floor `django-service-specs` at 0.30.0,
  up from 0.29.0**, the release whose `spec_caller_input_schema` takes
  `call_context=`.
- **`AGENT_TRANSPORT` is listed in `spec_tools.types`**, beside `AgentConventions`,
  so the sub-package's `__all__` names every public value its modules define. It was
  already exported from `django_spec_agents.spec_tools`, and nothing there changes.
- **The `[mcp]` bridge's guide says what transport a bridged call carries**:
  whatever django-spec-mcp stamps, which is none at the 0.9.0 floor and `"mcp"` from
  0.10.0. A test holds each against the installed release, now that the lock names
  0.10.0 and the floor job runs 0.9.0, and another runs a call whose run is a
  `MappingProxyType`, which the stamp is written over without editing it.

## [0.11.0] — 2026-11-08

Every call's context is built through the kernel's `build_call_context`, and the
transport value it carries is exported. The floor on `django-service-specs` rises
to 0.29.0, so a minor release.

### Added

- **`AGENT_TRANSPORT`, the value every call's context carries under
  `transport`, is exported from `django_spec_agents.spec_tools`.** It is the
  plain string `"agent"`, this package's own: the kernel lists no transports.
  A callable written for several transports compares the string and imports
  nothing; the quickstart now says what a callable reads here and which entries
  of the run's context a consumer can and cannot override.

### Changed

- **The `[specs]` extra and the dev group floor `django-service-specs` at
  0.29.0, up from 0.26.0.** Every call's context, and the one the listing asks
  its conditions with, is built through the kernel's `build_call_context`, with
  the run's `call_context` as its `base`, so the stamp is the last write.
  Nothing a callable reads changes: `transport` is `"agent"` over any entry the
  run carries, `action` is the tool's name, `request`, `view` and `format` are
  `None` where the run put none, and each call is handed a fresh `dict`. A
  project pinning `django-service-specs` below 0.29.0 must raise it with this
  release. The floor on `django-spec-mcp` does not move.

## [0.10.1] — 2026-11-07

Two notes in the docs. No change to the package.

### Added

- **The page on running from a worker says a test whose tool writes needs
  `django_db(transaction=True)`.** Under the default `thread_sensitive=True` a
  tool call runs on asgiref's shared thread, whose connection the test's
  transaction does not reach. A write that succeeds commits and outlives the
  test. On PostgreSQL the tool cannot see the test's uncommitted rows, so a
  write pointing at one fails with `IntegrityError` and a read misses them; on
  SQLite, once the test has written, every tool write fails on the test's lock
  (`database is locked`, or `database table is locked` on Django's default
  in-memory test database). Rows an async test makes with the async ORM are
  made on that same thread, so they commit too. A test asserting only a refusal
  that reads nothing the test made, with its rows made by the sync ORM, can keep
  the plain marker. The danger box on `thread_sensitive=False` now points there,
  since the default behaves the same.
- **The quickstart says a service reads its actor from `user`, not
  `request.user`.** A run that puts no request in its context, as a worker's
  or a test's started with `AgentDeps(user=...)` alone does, hands a service
  `request=None`, so a service recording its actor from `request.user` records
  no one. The principal reaches every callable as the kernel's `user`.

## [0.10.0] — 2026-11-07

A list reads the same on both routes, as `{"items": [...]}`, and the MCP bridge
hands the model a scalar rather than its content blocks. A wire change for
`[specs]` users, so a minor release.

### Changed

- **A list result on the `[specs]` route is `{"items": [...]}`, not a bare
  array.** A service presenting a list -- a `LIST` output re-read, a
  `many=True` call, a `returns_many=True` return -- now hands the model its rows
  under `items`, and its `return_schema` is an object with that one required
  property holding the array. The value decides, as in django-spec-mcp, so any
  list or tuple a tool returns is wrapped the same way, a presenter-less
  service's and a `render_output` override's included. A `many` or `returns_many` service declaring
  `allow_none=True` that returns `None` is `{"items": []}`, so its schema no
  longer admits `null`. This is the shape django-spec-mcp 0.9.0 serves the same
  spec in, so one spec reads the same through `SpecToolset` and `MCPToolset`,
  and `items` is where a list selector's page already holds its rows. **A wire
  change**: a consumer reading such a tool's result as a list reads
  `result["items"]` now. A list selector's page, and every result that is neither a
  list nor a tuple, is unchanged. A `metadata["json_schema"]["output"]` fragment
  on such a spec now annotates the object, as it annotates a list selector's
  page, so a fragment that constrained the array (`minItems`, say) restates it
  under `properties.items`.
- **The `[mcp]` extra requires django-spec-mcp 0.9.0**, the release whose wire
  the bridge reads: a list under `items`, and a scalar with no
  `structuredContent`.

### Fixed

- **`MCPToolset` hands the model a scalar result, not its content blocks.**
  django-spec-mcp 0.9.0 serves a scalar (a presenter-less service returning a
  bool, number or string) as its JSON text block with no `structuredContent`,
  and the bridge handed the model `[{"type": "text", "text": "3"}]` where it
  meant `3`. A result without `structuredContent` is now read from its one text
  block, parsed as JSON and kept as the raw text when it is not JSON; that
  covers a tool registered with `include_structured_content=False` too, which
  handed over the blocks the same way on every release. Content that is not one
  text block, such as an image, is still handed on as its blocks.

## [0.9.0] — 2026-11-05

The wording a toolset derives names `total` when its pages carry it, through a
placeholder an overriding project can use too.

### Added

- **An `{envelope}` placeholder in `AgentConventions`, and the derived wording
  names `total` under `include_total`.** 0.8.0's `include_total=True` put
  `total` on every list tool's page and in its `limit` description, but the
  instructions' pagination line and the sentence on each read-shaping parameter
  still listed the envelope without it. Their defaults now write the page
  through `{envelope}`, which the toolset renders with `total` when the flag is
  on and without it when it is off; off, the instructions and every tool
  definition are byte-identical to 0.8.0. `pagination`, `read_shaping_on_pages`
  and `query_param_on_pages` accept it: in `pagination` it is the page written as
  an object, in the other two the envelope's keys, listed.
  **For a project that overrides those fields**, nothing changes until it opts
  in: text without the placeholder is said exactly as written, flag or not, and
  so does not mention `total`. Writing `{envelope}` where the text names the page
  hands keeping that list true to the toolset. `read_shaping_on_pages`'s default
  names no envelope key, so it reads the same either way. Code that formats a
  default itself, `AgentConventions().pagination.format(page_size=...)`, now
  passes `envelope=` too, or raises `KeyError`.

## [0.8.0] — 2026-11-04

A list tool's page can say how many rows match, opted in per toolset.

### Added

- **`SpecToolset(include_total=True)` adds `total` to every list tool's page.**
  Beside `items`, `page`, `totalPages` and `hasNext`, `total` is how many rows
  the selector matched across every page, so a model asked "how many" reads one
  number instead of paging through the rows or multiplying `totalPages`. It
  costs no query: the kernel's `paginate_output` already counts the rows before
  slicing them, and the flag hands that count on. With it on, the tool's
  `return_schema` lists `total` as required and the `limit` description names
  it. Off by default, and off the envelope, the schemas and the descriptions are
  unchanged. `SpecCapability` takes the same keyword. The flag is read by the
  default `shape_page`, so a project wanting it on some tools only overrides that
  seam, and the toolset page carries the recipe for declared aggregates (sums
  over the same filtered rows) as such an override.
- **django-spec-mcp 0.8.1 in `uv.lock`**, from 0.6.0. Lock only; no floor moved.

## [0.7.1] — 2026-11-04

A tool call reads a Validator as it declares itself to that call, on
django-service-specs 0.26.0, and the MCP bridge's wording helpers move into the
bridge's own module.

### Changed

- **`integrations/utils.py` is folded into `integrations/mcp.py`.** Its wording
  helpers served two MCP bridges until 0.7.0 removed one, so `MCPToolset` now
  carries them as module-private functions and the module is gone. The
  `non_field_key` parameter went with it, since the bridge always passed the
  kernel's `NON_FIELD_ERRORS`. Nothing public moved and no tool's wording
  changed.

### Fixed

- **A tool call reads a Validator as it declares itself to that call.**
  django-service-specs 0.26.0 lets a Validator declare
  `parameters(self, *, call_context=None)`, and `SpecToolset` now hands the
  call's context to the two kernel helpers a call runs before dispatch. A value
  `tool_server_arguments` binds is checked against what the Validator declares
  to the call: one the call's declaration refuses raises `ImproperlyConfigured`
  naming the tool, the server's error, where the model was handed a retry
  naming an argument it never sent. A seed-named field the tool's schema offers
  but the call's declaration drops is filled by the registered seed, the
  model's value dropped, where the call was refused with `Unknown argument`. A
  key a typed provider fills stays the server's when only the call's
  declaration names it: the model's value is dropped, where a malformed one was
  handed back as a retry. The schema and the checks run when the toolset is
  built still describe the spec to no call. The kernel floor is now
  `>=0.26.0`.

## [0.7.0] — 2026-11-04

The drf-mcp bridge, deprecated in 0.6.0, is removed, and a tool can pick its
own schema strategy.

### Added

- **A tool can pick its own schema strategy.** `ToolSpec.schema_strategy` and
  `@tool(schema_strategy=...)` take a `SchemaStrategy` that overrides the
  registry's for that tool's `ToolBinding.input_schema`, so one `ToolRegistry`
  can derive some tools by hand and others through pydantic. `None`, the
  default, keeps the registry's strategy, so no existing schema changes. An
  unknown strategy is refused with `ValueError` at registration.

### Removed

- **The drf-mcp bridge is gone, after its minor of deprecation.** The
  `[drf-mcp]` extra, `DRFMCPToolset` and its module
  `django_spec_agents.integrations.drf_mcp` are removed; bridge a django-spec-mcp
  server with `[mcp]` and `MCPToolset` instead, serving the same operations as
  kernel specs. `build_tool_catalog` no longer takes `drf_mcp_server=`: pass the
  server as `mcp_server=`, or the call raises `TypeError`. A failed call's
  message no longer carries a `step:` label, which only drf-mcp's chains sent.
  django-ag-ui before 0.74.0 and django-admin-agent before 0.59.0 still accept
  `drf_mcp_server=` and import `DRFMCPToolset` for it, which now fails at the
  first request; they set no cap on this package, so a host passing that
  keyword moves to `mcp_server=` with a django-spec-mcp server first.
- **`ToolFailurePolicy`'s default pass-through set no longer holds DRF's
  `PermissionDenied`.** It holds Django's `PermissionDenied` and, with the
  kernel, `NotPermitted` and `PrincipalUnavailable`. When a project's own
  tool raises `rest_framework.exceptions.PermissionDenied`, the policy now
  converts it into a failed call. To keep it ending the run, list it in
  `ToolFailureConfig(reraise=(...))` beside the three defaults.

## [0.6.2] — 2026-11-03

A permission refusal through either MCP bridge now ends the run.

### Changed

- **A permission refusal through either MCP bridge ends the run.** `MCPToolset`
  and the deprecated `DRFMCPToolset` raise Django's `PermissionDenied` for
  JSON-RPC `-32006`, where they raised `RuntimeError`. `ToolFailurePolicy`
  passes a `PermissionDenied` through by default, but it converted the
  `RuntimeError` into a failed call. The run then went on, and the model could
  keep trying ids. A refusal now ends the run, as a refusal from a built-in tool
  already did. Every other protocol fault still raises `RuntimeError`. A
  transport test that expected a refused call to be marked failed while the run
  finished now sees the run end.

## [0.6.1] — 2026-11-03

Fixes to the tool schemas and to `SpecToolset`'s build-time checks. Nothing
public is added or removed; one parameter shape can become required, below.

### Fixed

- **`pydantic` is declared, at `>=2.12`.** The schema derivation imports
  `pydantic` and `pydantic_core` itself, which arrived only through
  `pydantic-ai-slim`. The floor is the one `pydantic-ai-slim` 2.58 requires, so
  no install resolves differently.
- **`SpecToolset` refuses a `many` spec whose list is named after a pool seed.**
  A mount registering a seed named like the spec's `many_argument` (`items`
  unless the spec names another), or a spec naming its list `request` or `view`,
  was built and advertised the list as a required argument, then failed every
  call with `ImproperlyConfigured`. The toolset now raises that at construction,
  naming the tool and the list. Nothing that worked is refused.
- **A string reference nested in a tool's annotation resolves for a
  `functools.partial` and a callable instance**, as it already did for a plain
  or decorated function. `build_input_schema` read globals from the object it
  was given, which for either has none, while `inspect.signature` evaluates the
  top level in the partial's `func` or in `type(fn).__call__`. A module-level
  `_N = int` behind `ids: list[Annotated["_N", ...]]` gave `items: {}` under the
  hand-built strategy and raised `NameError` at registration under
  `SchemaStrategy.PYDANTIC`; it now resolves under both.
- **The hand-built schema leaves out an infinite or NaN bound or example.**
  `Field(le=float("inf"))` gave `"maximum": Infinity` and `ge=nan` or
  `examples=[nan]` gave `NaN`, which JSON does not have: `json.dumps(...,
  allow_nan=False)` and strict parsers refuse the schema. Such a bound is now
  left out, as a `Decimal` one is, and so are examples holding such a float.
- **The hand-built schema reads a `Field` given as a parameter's default**,
  `n: int = Field(ge=1, description=...)`, as it reads one inside `Annotated`:
  its description, title, examples and bounds are carried, and its default is
  shown. **A parameter can become required:** one whose `Field` has no default
  is now listed in `required`, as `SchemaStrategy.PYDANTIC` lists it, where it
  was optional with only its type. `ToolRegistry.call` binds the arguments as
  given, so an omitted one reached the tool as the `FieldInfo` itself.
- **`SchemaStrategy.PYDANTIC` keys a property by its parameter's name, not by
  a `Field` alias.** `s: Annotated[str, Field(alias="other")]` was advertised as
  `other`, which `ToolRegistry.call` refused with `TypeError`, since it binds
  the arguments by name. The schema is now `model_json_schema(by_alias=False)`,
  agreeing with the call and with the hand-built strategy; a nested model's
  aliased fields are keyed by name as well.
- **`ToolRegistry.call` and `acall` give an omitted `Field` parameter its
  default.** With `m: int = Field(5, le=9)` and `m` left out, the tool received
  the `FieldInfo` object, while the hand-built schema advertises `default: 5`, so
  a model trusting the schema omitted `m` and the tool broke. The call now binds
  the field's default, calling a `default_factory` once per call. A `Field` with
  no default is required in the schema, so omitting it raises `TypeError` naming
  the tool and the parameter, rather than passing the `FieldInfo`.

## [0.6.0] — 2026-11-03

Runs on django-service-specs 0.23.0 and adds the in-process django-spec-mcp
bridge, deprecating the drf-mcp one.

### Added

- **The `[mcp]` extra and `MCPToolset`**, in
  `django_spec_agents.integrations.mcp`: the in-process bridge over a
  django-spec-mcp server (`django-spec-mcp>=0.2.0`), serving the server's
  kernel-spec tools to an agent without a network hop. It behaves as the drf-mcp
  bridge does: the server's own `tools/list` schemas, per-step availability with
  the reason for each tool left out, `ModelRetry` for refused arguments, an
  unknown name, `input_required` and a `shapes` value the presenter refuses,
  `ToolFailed` with a refusal's `(code: ...)`, and `RuntimeError` for a protocol
  fault, such as a permission refusing the user (`-32006`). One answer differs:
  a service asking for an input its spec does not declare in `reads=` is a
  `RuntimeError` (`-32603`), which django-spec-mcp refuses where drf-mcp
  degraded it to `input_required`.
  A selector's `AdditionalInputRequired` also differs from `[specs]`: it arrives
  as a service error, so `ToolFailed` here and `ModelRetry` there.
  Its toolset `id` is `"mcp"`. The bridge and the extra import no Django REST
  Framework.
- **`build_tool_catalog(mcp_server=)`**, the server whose tools the catalog
  lists, taking a django-spec-mcp server or a drf-mcp one. Passing it with
  `drf_mcp_server=` raises `TypeError`.
- **`SchemaStrategy` and `schema_strategy=`**, on `build_input_schema` and on
  `ToolRegistry`, choosing how a tool's JSON Schema is derived.
  `SchemaStrategy.HAND_BUILT`, the default, is the package's own mapping;
  `SchemaStrategy.PYDANTIC` returns the `model_json_schema()` of a pydantic
  model over the same parameters, with pydantic's titles, `anyOf` for
  `X | None`, defaults and `$defs`, and raises where pydantic does. A value
  outside the enum raises `ValueError`. The schema the agent offers the model
  for an `@tool` tool is pydantic-ai's under either.

### Deprecated

- **The `[drf-mcp]` extra and `DRFMCPToolset`**: constructing the toolset warns
  `DeprecationWarning`, naming `MCPToolset` and `[mcp]`. Its behaviour is
  unchanged, bar the destructive-hint rule under Changed. Both are removed in
  the next minor.
- **`build_tool_catalog(drf_mcp_server=)`**, which warns `DeprecationWarning`
  and lists the server's tools as `mcp_server=` does. Removed in the next minor.

### Changed

- **The `[specs]` floor is django-service-specs 0.23.0**, the release
  django-spec-mcp 0.2.0 requires, so the lock and the lowest-versions job both
  resolve it; it was 0.16.0. `SpecToolset` advertises the kernel's
  `spec_caller_input_schema` in place of its own reading of `spec_input_schema`.
  Off a `many` spec the schema is unchanged. On a `many` spec each row is now
  read by what `input_data=` fills, as dispatch reads it: a row field it is
  annotated to fill leaves the row's `properties`, and one it may fill, or any
  field beside an untyped provider, is offered and not required. The rows used
  to require every field as declared.
- **A `DRFMCPToolset` tool registered `annotations={"destructiveHint": False}`
  is no longer gated.** The toolset marked a tool destructive on
  `readOnlyHint: False` alone, so `ToolGuard` kept gating a mutation its project
  had declared non-destructive; only a read-only override exempted it. A tool is
  now marked unless its `readOnlyHint` is true or its `destructiveHint` is
  false, which is how MCP reads the pair and how django-spec-mcp documents the
  override. A tool listed with no `annotations` is still not marked. A project
  that relied on the gate for such a mutation names it in `require_approval`.
  The new `MCPToolset` follows the same rule.
- **`ToolGuard` reads a tool's MCP annotations as the bridges do.** A tool
  whose metadata carries `annotations`, as `SpecToolset` writes them and as a
  remote MCP client stores a server's, was gated on `readOnlyHint: False` alone.
  A remote tool registered `annotations={"destructiveHint": False}` was gated
  where the in-process bridges leave it alone, and one carrying only
  `destructiveHint: True` was not gated where they mark it. The guard now gates a
  tool whose annotations say anything unless `readOnlyHint` is true or
  `destructiveHint` is false, a `None` field counting as unsaid; annotations
  that say nothing, `{}` or every field `None` (a server that sent an empty
  annotations object), still gate nothing. A project that relied on the gate
  for a remote `destructiveHint: False` mutation names it in
  `require_approval`. A remote tool whose annotations carry only `title`,
  `idempotentHint` or `openWorldHint` is now gated, as MCP's defaults read it;
  `exempt` un-gates it.

### Fixed

- **`build_input_schema` gave an `Annotated[T, ...]` parameter an empty schema.**
  `n: Annotated[int, Field(description=..., ge=1)]` produced `{"n": {}}`, so a
  schema built with it and attached through `toolsets=` imposed no type. It now
  reads `T`, including inside `list[...]` and `X | None`. An `@tool` tool the
  agent offers was never affected: pydantic-ai derives the model's schema from
  the function, `Field` included.
- **`build_input_schema` dropped a `Field`'s description and bounds.** Under the
  default strategy, `Annotated[int, Field(description="How many.", ge=1)]` now
  advertises `description` and `minimum: 1`. A `Field`'s `title` (only when one
  is passed) and `examples` are carried, and `ge`, `gt`, `le`, `lt`,
  `multiple_of`, `min_length`, `max_length` and `pattern`, from a `Field` or from
  bare `annotated_types` metadata, map to their JSON Schema keywords, a length
  to `minLength`, `minItems` or `minProperties` by what it bounds. Every value
  carried serialises to JSON: a bound that is not an `int` or `float` (a
  `Decimal`, a `date`) is left out, and `examples` are rendered in JSON mode.
  A schema without such metadata is unchanged.
- **`build_input_schema` gave a nested string reference an empty schema.**
  `Annotated["int", Field(ge=1)]`, `list[Annotated["int", "t"]]` and
  `list["int"]` produced `{}` where the reference stood; it is now resolved
  against the function's module globals, so each gives `{"type": "integer"}`
  (with `minimum: 1` for the first). A reference that does not resolve is still
  an empty fragment under the default strategy, and a `NameError` under
  `SchemaStrategy.PYDANTIC`.

## [0.5.0] — 2026-10-31

Requires Python 3.11 and pydantic-ai 2.58, as the rest of the family now does.

### Changed

- **Python 3.10 is dropped.** `requires-python` is `>=3.11`, the 3.10 classifier
  and its CI jobs are gone, and the lint target is Python 3.11.
- **`pydantic-ai-slim` is floored at 2.58**, in the core install and in the
  `[anthropic]`, `[openai]` and `[google]` extras, where the extras were at 2.16
  and 2.33. pydantic-ai 2.58.0 fixes GHSA-5pfm-2g3g-gh85, an advisory in its
  UI adapters (AG-UI and Vercel AI). This package imports neither (django-ag-ui
  serves AG-UI), so the floor does not by itself fix anything here: it lets the lock leave
  pydantic-ai 2.54.0, the last release that supports Python 3.10, and keeps the
  Python line in step with it. The lock now resolves pydantic-ai 2.61.0.
- Code, comments and tests that carried Python 3.10 or pydantic-ai releases
  before 2.55 are removed: the `asyncio.TimeoutError` alias in the dispatch
  timeout handler, a `NotRequired` test row that only differed on 3.10, and the
  audit tests' and documentation's account of how hooks ran before pydantic-ai
  2.54. Behaviour is unchanged.

## [0.4.1] — 2026-10-26

Runs on django-service-specs 0.16.0, as 0.4.0 does. A toolset binding a
reflected read named `request` or `view` through `tool_server_arguments` now
fails when it is built, where before the binding was dropped on every call.

### Fixed

- A required field of a service's Validator, beside its `input_data=` provider,
  is advertised and not required when that provider fills or may fill it,
  as a read beside a `kwargs=` provider already was. Beside a provider that
  returns no `TypedDict` every field is optional in the tool's schema; beside a
  typed one, the keys whose value admits `UnsetType` are. Dispatch never
  demanded such a field of the model, so the schema told it to send values the
  server supplies. A field nobody fills is still handed back to the model,
  by the kernel before the Validator runs, and a lookup parameter stays
  required. The rows of a `many` service are not relaxed.
- A `tool_server_arguments` binding on a reflected read named `request` or
  `view` is refused when the toolset is built, naming the tool, as a binding on
  a name a registered pool seed fills already was. Every call registers both
  names as seeds from the run's context, so the seed filled the read on every
  call and the binding was dropped without a word: the selector got `None` and
  nothing was logged.
- A seed `call_seeds` returns under a name `tool_server_arguments` binds or
  withholds for that tool is refused at the call with `ImproperlyConfigured`
  naming the tool. It used to win silently: the selector was handed the seed's
  value, the server's bound value was dropped, a withheld read was filled anyway,
  and nothing was logged. The same seed registered on the mount's `pool_seeds`
  was already refused when the toolset was built; a per-call seed now answers to
  the same check. A bound Validator field with a seed of the same name still
  works as it does on the mount: the field takes the bound value and the service
  parameter the seed.

## [0.4.0] — 2026-10-26

Runs on django-service-specs 0.16.0. A project with a read, shape, `many` list
or Validator field named `shapes` must rename it before upgrading, since the
kernel now reserves that name; the advertised tool schemas are unchanged.

### Added

- A selector, provider or service can read the call's shape values by declaring
  `shapes`, which the kernel hands it as a read-only mapping (empty on a spec
  declaring none). A value both halves need, as django-restql's `query` is for
  eager loading and field selection, can now be one shape rather than a read
  relayed through `call_context`; the relay remains for a value that is a read.
- A presenter overriding the kernel's `Presenter.presented_rows(values,
  context)` sees a whole page at once, for a lookup batched over its rows. The
  toolset slices a list before it renders, so it is called once per page served,
  with exactly that page's rows.

### Changed

- **Breaking, passed through from the kernel:** the `[specs]` floor is
  django-service-specs 0.16.0, which reserves `shapes` as the name of that seed.
  A read, shape or `many` list named `shapes` is now refused when the spec is
  declared, and a Validator field of that name when the toolset is built, so
  rename it for what it holds. The same floor moves the `return_schema` of a
  spec declaring `shapes=`, which requires no row field at any depth, to the
  kernel's `spec_output_schema` instead of a rewrite here; the advertised schema
  is unchanged.

## [0.3.0] — 2026-10-26

A tool's advertised schemas now say what dispatch holds a call to, which
changes them for two kinds of spec: one whose `kwargs=` provider has no
`TypedDict` return, and one declaring `shapes=`. Read Changed before upgrading
a project with either.

### Added

- Every call's context carries `transport`, set to `"agent"`, beside `action`.
  A provider, a selector, a permission check or a presenter declaring
  `call_context` reads it to tell a call an agent made from one over HTTP,
  which the request alone no longer says once the run carries the request it
  arrived on. A run's own `transport` entry is replaced, as its `action` is,
  and an affordance condition asked while the tools are listed sees the same
  value.
- The quickstart shows how one read reaches both the selector and the
  presenter, as django-restql's `query` drives eager loading and field
  selection: the selector takes it and writes it to the call's context, which
  the presenter is handed on each row of the page.

### Changed

- A tool's `parameters_json_schema` no longer lists in `required` a read that a
  `kwargs=` provider of the same seat may fill without saying which keys it
  fills: one with no return annotation, one annotated a plain `dict` (or
  `dict[str, Any]`), a lambda, or one whose annotation does not resolve. Such a
  read is still advertised. The call was already served without it, since the
  kernel's `server_owned_keys` asks a transport to demand neither such a read
  nor a key a provider may decline, so the schema promised the model a
  requirement the call never held it to. A call leaving the read out when the
  provider does not fill it either is handed back to the model, naming the
  read, as before; that now costs a retry round where the schema used to
  prevent it. To keep the reads required, annotate the provider's return: a
  `TypedDict` naming the keys it fills, or, for one that only reads and fills
  nothing, an empty `TypedDict` declared at module level.
- A spec declaring `shapes=` no longer lists a row's fields in `required` in the
  tool's `return_schema`, at any depth. A shape reaches the presenter alone, and
  one that selects fields leaves keys out, so the model was promised fields a
  selection drops. The `affordances` key each row carries, and a list tool's
  page envelope, stay required. A spec declaring no shapes is described as
  before.

## [0.2.1] — 2026-10-26

### Fixed

- `tool_calling_model` and `streaming_tool_calling_model` in
  `django_spec_agents.testing` call the tool again with `retry_args` on
  pydantic-ai 2.60 and later. From 2.60 a tool's `ModelRetry`, or arguments that
  failed validation, is recorded as the call's own `ToolReturnPart` marked
  `outcome="retried"` rather than as a `RetryPromptPart`, and the doubles read
  that as an answer and ended the run on the failed attempt. Both shapes are
  read now.

## [0.2.0] — 2026-10-23

`spec_tools` serves django-service-specs specs, the kernel's `ServiceSpec` and
`SelectorSpec`, and imports nothing from Django REST Framework or any other
spec library. Each entry below describes what a kernel-declared spec sees. A
project moving from `django-pydantic-agent` or `djangorestframework-pydantic-ai`
starts at [Moving from the old packages](https://artui.github.io/django-spec-agents/moving/).

### Added

- `AgentDeps.call_context`, one dict per run. Each tool call is handed its own
  copy, with `action` set to the tool's name and `request`, `view` and `format`
  set to `None` where the run put none, so what a stage writes during one call
  does not reach the next. A deps type without the field gets a fresh context
  per call.
- `SpecToolset.call_seeds(*, ctx, tool_name)`, an overridable hook returning the
  call's own seeds, name to resolver, registered over the toolset's
  `pool_seeds`. It is also asked once per conditioned tool when the tools are
  listed. A name the toolset's `pool_seeds` registers too is refused with
  `ValueError`, and a seed for a read the spec declares in `reads=` with
  `ImproperlyConfigured`. A parameter the hook fills that is read off the
  callable's signature is served from the seed, and a value the model sends
  for it is replaced; leave the name out of the spec's reads to keep it out of
  the schema as well.
- `SpecToolset` and `SpecCapability` serve the kernel's specs, in a mapping or a
  `SpecRegistry`. Every spec is read through `kernel_spec`, so what a tool
  advertises, fills and refuses is the compiled spec's. A read declared
  `nullable` keeps a `null` the model sends as its value.
- The toolset reads an optional `unsendable` attribute on a spec's Validator,
  a collection of field names the Validator requires and fills itself, so no
  call can send them. It refuses at build, with `ImproperlyConfigured` naming
  the tool and the field, a non-partial service whose Validator lists one. A
  Validator without the attribute names none, and a partial service is not
  refused.

### Removed

- **Breaking:** the `json_schema_registry=` keyword of `SpecToolset` and
  `SpecCapability`. A tool's input schema is the kernel's `spec_input_schema`
  of the compiled spec and its return schema the kernel's
  `spec_output_schema`, with no registry laid over either. A field's schema is
  whatever the spec compiles for it, and a `filter_set`'s filter is described
  as the kernel derives it from the filter set: a `NumberFilter` subclass is a
  decimal string, whatever type a project meant by it. A toolset-wide rule
  has no replacement; describe the field on the spec instead.
- **Breaking:** the `[specs]` extra installs `django-service-specs` alone, at
  `>=0.15.0`. `spec_tools` imports nothing from Django REST Framework or
  djangorestframework-services, and a djangorestframework-services spec is no
  longer a supported source. Declare each spec on the kernel: a read is a
  `Parameter` in `reads=`, a read-shaping argument one in `shapes=`, and a
  field's audience a `FieldMarking` on the presenter's output.
- The `[filter]` extra. Nothing in this package imports django-filter: a
  project declaring a `filter_set` has it installed already, and
  `django-service-specs[filter]` declares it for the kernel's own use. A
  project that relied on the extra to install django-filter declares
  `django-filter` directly, or uses the kernel's `django-service-specs[filter]`.
- `SpecToolset.build_context` and `SpecToolset.output_extras`, and the
  `http_request=`, `get_http_request=` and `host=` keywords of `SpecToolset` and
  `SpecCapability`. Each named a request or view the toolset built for a call,
  and the toolset builds none now:
  - a `build_context` override becomes a `call_seeds` override; a value a
    callable or a permission check reads is a seed it returns, and the tool's
    name is in the call's context under `action`;
  - the request a run arrived on is `call_context["request"]`, put there by
    whoever starts the run, where `http_request=` and `get_http_request=` named
    it. A presenter can read it there to make a URL absolute, for example with
    `request.build_absolute_uri`, where `host=` named one; the kernel's
    presenters do not do this;
  - `output_extras` goes with the `page`, `result` and `instance` keys it
    handed output-context providers: the kernel presents a result row by row.

### Changed

- `render_output` is `render_output(spec, result, *, ctx, projection)` and
  defaults to the kernel's `present_for_audience`. An override that wants the
  unprojected payload calls the kernel's `present(spec, result)`.
- What a call carries besides its arguments. A permission check is asked
  through the kernel's `PermissionCheck`: a keyword `arguments` is handed the
  call's arguments, `call_context` the call's context and a keyword named after
  a registered seed that seed's value. A selector or provider declaring
  `request` or `view` receives `None` unless the run puts one in `call_context`
  or a `call_seeds` override returns one.
- A read a selector or provider takes, by name or through `**kwargs`, is that
  callable's argument only; a read no callable takes is one of the spec's
  `shapes` and reaches the presenter. The tool's schema describes a taken read
  as an argument rather than as shaping each item, and the instructions'
  read-shaping line names only the shapes. An explicit `null` under a read or
  shape that is not `nullable` is treated as omitted, and its declared
  default, when it has one, answers.
- The failure policy's default `reraise` set now includes the kernel's
  `NotPermitted` and `PrincipalUnavailable`, so a refusal from the kernel's
  dispatch, including a deactivated principal, ends the run as Django's
  `PermissionDenied` does, rather than reaching the model as a failed tool
  call.
- The instructions block no longer names Django REST Framework.
  `AgentConventions.base` now opens "The following tools call this
  application's services and selectors." Every deployed agent reads this line
  on every step, so a deployment that pinned the old text will see the
  difference, and an override derived from the default, such as
  `AgentConventions().base.replace("Django REST Framework", ...)`, now replaces
  nothing.
- `SpecToolset` runs each call through the kernel's `dispatch` on the compiled
  spec. What a model and a run see of that:
  - An argument no parameter declares is refused in the kernel's words, one
    line per key: `note: Unknown argument.` where it was
    `Unexpected argument(s): 'note'.`
  - A call wrong in several places is handed one retry naming each, a line
    apiece: a service call sending a mistyped lookup value and leaving out an
    input field hears `pk: Expected a string.` and
    `name: This field is required.` together, where it heard about `pk` alone
    and about the field on its next turn.
  - A call's arguments are checked before its permissions, so a malformed call
    to a tool its caller may not use is handed back as a retry naming the
    argument, where it used to be refused with `PermissionDenied`.
  - A permission refusal is the kernel's `NotPermitted`, and a deactivated
    principal its `PrincipalUnavailable`; Django's own `PermissionDenied`,
    raised bare by a service, is the same refusal. Every refusal is logged at
    `WARNING` naming the tool.
  - A spec with no permissions, served by a toolset built with
    `require_permissions=False`, still runs unchecked, and only that spec: a
    spec that declares a check is asked it on every call.
  - **Breaking:** a filter-owned `ordering` is an array of sort names, and one
    sent as a string is handed back as a retry, `ordering: Expected an array.`,
    where it used to be split on commas. That includes an empty string, which
    used to mean no sort: leave the argument out instead.
  - Under `UnknownArguments.IGNORE`, an argument sent beside a many-spec's
    list is now dropped rather than refused, as any undeclared key is, so a
    deployed agent that relied on the refusal no longer gets it. `REJECT`
    still refuses it.
  - A registered pool seed fills a selector's, a target lookup's or a spread
    service's parameter of its name. When the spec declares that parameter,
    the model's own argument of the name is dropped before dispatch. A
    Validator field named like a registered seed is the model's to send: it is
    validated into `data`, and the service's parameter of that name still
    receives the seed's value. On a many-spec each row's field is validated
    the same way, where each row used to be refused as missing it.
  - The kernel closes a call's argument set, so under the default
    `UnknownArguments.REJECT` these are now refused where they used to be
    dropped or served: every key sent to a selector taking a bare `**kwargs`,
    which declares no name; an argument named like a registered seed that the
    spec never declares; and an argument named like one of the dispatcher's
    own, such as `user`, which the dispatcher fills where a selector or
    service reads it and no schema advertises as a parameter. `IGNORE` drops
    each of them, and none reaches the callable.
- `SpecToolset` reads each tool's input schema off the kernel's
  `spec_input_schema`, less the names the server fills, and its return schema
  off the kernel's `spec_output_schema`. What a model sees of that:
  - The input schema states `additionalProperties: false` under
    `UnknownArguments.REJECT` only, at the top and on each row of a many-spec's
    list, and nothing under `IGNORE`, which serves a call carrying an
    undeclared key.
  - A filter-owned `ordering` is advertised as an array of the filter's sort
    names, at most 1000 of them.
  - A toolset built from `registry.specs()` advertises the spec's reads, as one
    built from the registry does.
  - A `NumberFilter` is advertised as the decimal string its field parses, not
    as a JSON number.
  - A parameter admitting `None` is one node whose `type` lists `"null"`, where
    it was a choice of two nodes.
  - `required` lists names in the kernel's order, which puts the spec's reads
    before the list a many-spec takes, where the reads used to come last.
  - A read's declared default reaches the callable when a call leaves the read
    out, from a registry or a mapping.
  - A spec's `metadata["json_schema"]` fragments are merged over the kernel's
    schemas key by key, `input` over the input schema and `output` over the
    return schema.
- A read declared `required=True` with a `default` is no longer refused when
  the toolset is built; the default answers a call that leaves it out, as the
  kernel reads it.
- **Breaking:** a call is answered by the kernel's refusals, and Django's own
  `PermissionDenied`, only. Its
  `NotPermitted` and `PrincipalUnavailable`, and Django's own
  `PermissionDenied`, are a denial, logged and re-raised, and its `InvalidArguments` and `ServiceValidationError`, raised
  while dispatching or while rendering a read-shaping argument the model sent,
  are handed back to the model as a retry. Django REST Framework's
  `PermissionDenied` and `ValidationError` are neither any longer: one raised
  during a call escapes it unchanged, so a callable that raises them has to
  raise the kernel's instead.
- Two more declarations are refused when the toolset is built, with
  `ImproperlyConfigured` naming the tool, failing the whole toolset where its
  other tools used to build:
  - a Validator field sharing the name of a parameter of the service's
    target lookup, which no call can serve;
  - a `metadata["json_schema"]` whose `output` phase is not a mapping. A key
    naming no phase, and an `input` phase that is not a mapping, were refused
    in the same words already.
- **Breaking:** the default `id` of `SpecToolset` and `SpecCapability` is
  `spec-tools`, where it was `drf-specs`. A project that keys anything on the
  id, such as a deferred capability's catalog entry or a log filter, passes
  `id="drf-specs"` to keep it.
- **Breaking:** a tool built from a bare mapping, such as
  `registry.specs()`, is checked as a registry-built one is: a read the spec
  declares under a registered pool seed's name, at the top level or on a
  service's target lookup, fails the whole toolset when it is built, with
  `ImproperlyConfigured` naming the tool, where the tool used to build and
  every call to it was refused. So does a shape under `page`, `limit` or
  `ordering`, on a list or a retrieve tool: a mapping used to build it.
  Rename the read. A registry and its mapping now build the same tools, and
  the instructions' read-shaping line names a mapping-built tool's shapes
  too.
- A value in `specs` that compiles to no spec raises `TypeError` in the
  kernel's words, prefixed with the tool's name, rather than the toolset's
  own.
- A refusal keyed under Django's `__all__` is read as a message about the
  whole input, without the key, as one under `non_field_errors` is.

### Known differences

- A `returns_many` service with no output selector that returns a single row
  fails with the presenter's error out of the call, where it was a
  configuration error naming what the service returned.
- A selector taking `**kwargs` beside a `filter_set` receives the FilterSet's
  values, `ordering` among them, in its catch-all; they belong to the filter
  step and used to be withheld.

## [0.1.0] — 2026-10-21

### Added

- One package for Pydantic-AI agents in Django, in two halves. The agent host was
  published as `django-pydantic-agent`
  ([changelog](https://github.com/Artui/django-pydantic-agent/blob/main/CHANGELOG.md));
  `django_spec_agents.spec_tools`, behind the `[specs]` extra, was published as
  `djangorestframework-pydantic-ai`
  ([changelog](https://github.com/Artui/djangorestframework-pydantic-ai/blob/main/CHANGELOG.md)).
  The package root never imports `spec_tools`, so the host installs and runs
  without the extra.
- `django_spec_agents.testing` holds the run-loop test doubles. It imports
  pydantic-ai only, and the package root does not import it. It replaces
  `spec_tools.testing`.

### Changed

- The store app's label is `django_spec_agents_store`, and its tables, named
  constraints and named indexes are named after it. One migration, `0001_initial`,
  creates them on a fresh database and, on one migrated through
  `django-pydantic-agent`'s store, renames its tables, named constraints, named
  indexes, PostgreSQL's `_like` index on the attachment file column, content types
  and migration records in place, so the upgrade is a single `migrate`. The other
  objects Django named itself keep their old names on PostgreSQL. A database short of
  that store's last migration is refused with a message naming it.
- `DESTRUCTIVE_METADATA_KEY` is `"django_spec_agents.destructive"`.
- The attachments toolset id is `django-spec-agents-attachments`.
- The `ImproperlyConfigured` raised when a model cannot be built, and the error
  `ToolFailurePolicy` logs when it converts a tool's failure, open with
  `django-spec-agents: `.
- The audit `ContextVar` is named `django_spec_agents.audit.execution`.
- The `[drf-mcp]` extra requires `djangorestframework-mcp-server>=0.53.1`, the
  release that requires `django-service-specs>=0.10.0`, so a selector raising
  `Http404` is a missing row on that route as it is through `spec_tools`.
- The enums and constants moved from `constants.py` to one module each under
  `django_spec_agents.types`; the root names are unchanged, and
  `django_spec_agents.constants` is gone.

### Fixed

- A registry tool whose name differs from its function's, through
  `@tool(name=...)` or a `ToolSpec` registered directly, is now offered to the
  model under its registered name. It was offered under the function's own name,
  so a destructive tool carrying such a name was never collected by `ToolGuard`
  and ran without approval under an enabled guard, and the audit record and tool
  catalog named it differently from each other. A `description=` override now
  reaches the model too; a tool with neither override is offered exactly what it
  was. **Anything that named such a tool by its function name must now use the
  registered name**: a `require_approval` or `exempt` entry, an approval prompt,
  and a query on the audit or step store's `tool_name`. A `require_approval`
  entry left on the function name no longer matches, so that tool runs without
  approval.

### Removed

- `SpecToolset` and `SpecCapability` no longer take the mount-level channel keywords
  `query_params=`, `tool_query_params=`, `url_kwargs=` and `tool_url_kwargs=`;
  passing one raises `TypeError`. A spec declares the channels it reads with `reads=`
  on the spec itself, and a value the server supplies goes in
  `tool_server_arguments`.
- `django_spec_agents.spec_tools` exports `AgentConventions`, `SpecCapability` and
  `SpecToolset` only. `AgentDeps` comes from `django_spec_agents`, and `QueryParam`
  and `UrlKwarg` from `rest_framework_services`; the `spec_tools.types` modules for
  them are gone.

[Unreleased]: https://github.com/Artui/django-spec-agents/compare/v0.83.0...HEAD
[0.83.0]: https://github.com/Artui/django-spec-agents/compare/v0.82.0...v0.83.0
[0.82.0]: https://github.com/Artui/django-spec-agents/compare/v0.81.0...v0.82.0
[0.81.0]: https://github.com/Artui/django-spec-agents/compare/v0.80.0...v0.81.0
[0.80.0]: https://github.com/Artui/django-spec-agents/compare/v0.79.0...v0.80.0
[0.79.0]: https://github.com/Artui/django-spec-agents/compare/v0.78.0...v0.79.0
[0.78.0]: https://github.com/Artui/django-spec-agents/compare/v0.77.0...v0.78.0
[0.77.0]: https://github.com/Artui/django-spec-agents/compare/v0.76.0...v0.77.0
[0.76.0]: https://github.com/Artui/django-spec-agents/compare/v0.75.0...v0.76.0
[0.75.0]: https://github.com/Artui/django-spec-agents/compare/v0.74.0...v0.75.0
[0.74.0]: https://github.com/Artui/django-spec-agents/compare/v0.73.0...v0.74.0
[0.73.0]: https://github.com/Artui/django-spec-agents/compare/v0.72.0...v0.73.0
[0.72.0]: https://github.com/Artui/django-spec-agents/compare/v0.71.0...v0.72.0
[0.71.0]: https://github.com/Artui/django-spec-agents/compare/v0.70.0...v0.71.0
[0.70.0]: https://github.com/Artui/django-spec-agents/compare/v0.69.0...v0.70.0
[0.69.0]: https://github.com/Artui/django-spec-agents/compare/v0.68.0...v0.69.0
[0.68.0]: https://github.com/Artui/django-spec-agents/compare/v0.67.0...v0.68.0
[0.67.0]: https://github.com/Artui/django-spec-agents/compare/v0.66.0...v0.67.0
[0.66.0]: https://github.com/Artui/django-spec-agents/compare/v0.65.0...v0.66.0
[0.65.0]: https://github.com/Artui/django-spec-agents/compare/v0.64.0...v0.65.0
[0.64.0]: https://github.com/Artui/django-spec-agents/compare/v0.63.0...v0.64.0
[0.63.0]: https://github.com/Artui/django-spec-agents/compare/v0.62.0...v0.63.0
[0.62.0]: https://github.com/Artui/django-spec-agents/compare/v0.61.0...v0.62.0
[0.61.0]: https://github.com/Artui/django-spec-agents/compare/v0.60.0...v0.61.0
[0.60.0]: https://github.com/Artui/django-spec-agents/compare/v0.59.0...v0.60.0
[0.59.0]: https://github.com/Artui/django-spec-agents/compare/v0.58.0...v0.59.0
[0.58.0]: https://github.com/Artui/django-spec-agents/compare/v0.57.0...v0.58.0
[0.57.0]: https://github.com/Artui/django-spec-agents/compare/v0.56.0...v0.57.0
[0.56.0]: https://github.com/Artui/django-spec-agents/compare/v0.55.0...v0.56.0
[0.55.0]: https://github.com/Artui/django-spec-agents/compare/v0.54.0...v0.55.0
[0.54.0]: https://github.com/Artui/django-spec-agents/compare/v0.53.0...v0.54.0
[0.53.0]: https://github.com/Artui/django-spec-agents/compare/v0.52.0...v0.53.0
[0.52.0]: https://github.com/Artui/django-spec-agents/compare/v0.51.0...v0.52.0
[0.51.0]: https://github.com/Artui/django-spec-agents/compare/v0.50.1...v0.51.0
[0.50.1]: https://github.com/Artui/django-spec-agents/compare/v0.50.0...v0.50.1
[0.50.0]: https://github.com/Artui/django-spec-agents/compare/v0.49.0...v0.50.0
[0.49.0]: https://github.com/Artui/django-spec-agents/compare/v0.48.0...v0.49.0
[0.48.0]: https://github.com/Artui/django-spec-agents/compare/v0.47.0...v0.48.0
[0.47.0]: https://github.com/Artui/django-spec-agents/compare/v0.46.0...v0.47.0
[0.46.0]: https://github.com/Artui/django-spec-agents/compare/v0.45.0...v0.46.0
[0.45.0]: https://github.com/Artui/django-spec-agents/compare/v0.44.0...v0.45.0
[0.44.0]: https://github.com/Artui/django-spec-agents/compare/v0.43.0...v0.44.0
[0.43.0]: https://github.com/Artui/django-spec-agents/compare/v0.42.0...v0.43.0
[0.42.0]: https://github.com/Artui/django-spec-agents/compare/v0.41.0...v0.42.0
[0.41.0]: https://github.com/Artui/django-spec-agents/compare/v0.40.0...v0.41.0
[0.40.0]: https://github.com/Artui/django-spec-agents/compare/v0.39.0...v0.40.0
[0.39.0]: https://github.com/Artui/django-spec-agents/compare/v0.38.0...v0.39.0
[0.38.0]: https://github.com/Artui/django-spec-agents/compare/v0.37.0...v0.38.0
[0.37.0]: https://github.com/Artui/django-spec-agents/compare/v0.36.0...v0.37.0
[0.36.0]: https://github.com/Artui/django-spec-agents/compare/v0.35.0...v0.36.0
[0.35.0]: https://github.com/Artui/django-spec-agents/compare/v0.34.0...v0.35.0
[0.34.0]: https://github.com/Artui/django-spec-agents/compare/v0.33.0...v0.34.0
[0.33.0]: https://github.com/Artui/django-spec-agents/compare/v0.32.0...v0.33.0
[0.32.0]: https://github.com/Artui/django-spec-agents/compare/v0.31.0...v0.32.0
[0.31.0]: https://github.com/Artui/django-spec-agents/compare/v0.30.0...v0.31.0
[0.30.0]: https://github.com/Artui/django-spec-agents/compare/v0.29.0...v0.30.0
[0.29.0]: https://github.com/Artui/django-spec-agents/compare/v0.28.0...v0.29.0
[0.28.0]: https://github.com/Artui/django-spec-agents/compare/v0.27.0...v0.28.0
[0.27.0]: https://github.com/Artui/django-spec-agents/compare/v0.26.1...v0.27.0
[0.26.1]: https://github.com/Artui/django-spec-agents/compare/v0.26.0...v0.26.1
[0.26.0]: https://github.com/Artui/django-spec-agents/compare/v0.25.1...v0.26.0
[0.25.1]: https://github.com/Artui/django-spec-agents/compare/v0.25.0...v0.25.1
[0.25.0]: https://github.com/Artui/django-spec-agents/compare/v0.24.1...v0.25.0
[0.24.1]: https://github.com/Artui/django-spec-agents/compare/v0.24.0...v0.24.1
[0.24.0]: https://github.com/Artui/django-spec-agents/compare/v0.23.0...v0.24.0
[0.23.0]: https://github.com/Artui/django-spec-agents/compare/v0.22.0...v0.23.0
[0.22.0]: https://github.com/Artui/django-spec-agents/compare/v0.21.0...v0.22.0
[0.21.0]: https://github.com/Artui/django-spec-agents/compare/v0.20.1...v0.21.0
[0.20.1]: https://github.com/Artui/django-spec-agents/compare/v0.20.0...v0.20.1
[0.20.0]: https://github.com/Artui/django-spec-agents/compare/v0.19.0...v0.20.0
[0.19.0]: https://github.com/Artui/django-spec-agents/compare/v0.18.0...v0.19.0
[0.18.0]: https://github.com/Artui/django-spec-agents/compare/v0.17.0...v0.18.0
[0.17.0]: https://github.com/Artui/django-spec-agents/compare/v0.16.0...v0.17.0
[0.16.0]: https://github.com/Artui/django-spec-agents/compare/v0.15.0...v0.16.0
[0.15.0]: https://github.com/Artui/django-spec-agents/compare/v0.14.0...v0.15.0
[0.14.0]: https://github.com/Artui/django-spec-agents/compare/v0.13.0...v0.14.0
[0.13.0]: https://github.com/Artui/django-spec-agents/compare/v0.12.0...v0.13.0
[0.12.0]: https://github.com/Artui/django-spec-agents/compare/v0.11.0...v0.12.0
[0.11.0]: https://github.com/Artui/django-spec-agents/compare/v0.10.1...v0.11.0
[0.10.1]: https://github.com/Artui/django-spec-agents/compare/v0.10.0...v0.10.1
[0.10.0]: https://github.com/Artui/django-spec-agents/compare/v0.9.0...v0.10.0
[0.9.0]: https://github.com/Artui/django-spec-agents/compare/v0.8.0...v0.9.0
[0.8.0]: https://github.com/Artui/django-spec-agents/compare/v0.7.1...v0.8.0
[0.7.1]: https://github.com/Artui/django-spec-agents/compare/v0.7.0...v0.7.1
[0.7.0]: https://github.com/Artui/django-spec-agents/compare/v0.6.2...v0.7.0
[0.6.2]: https://github.com/Artui/django-spec-agents/compare/v0.6.1...v0.6.2
[0.6.1]: https://github.com/Artui/django-spec-agents/compare/v0.6.0...v0.6.1
[0.6.0]: https://github.com/Artui/django-spec-agents/compare/v0.5.0...v0.6.0
[0.5.0]: https://github.com/Artui/django-spec-agents/compare/v0.4.1...v0.5.0
[0.4.1]: https://github.com/Artui/django-spec-agents/compare/v0.4.0...v0.4.1
[0.4.0]: https://github.com/Artui/django-spec-agents/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/Artui/django-spec-agents/compare/v0.2.1...v0.3.0
[0.2.1]: https://github.com/Artui/django-spec-agents/compare/v0.2.0...v0.2.1
[0.2.0]: https://github.com/Artui/django-spec-agents/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/Artui/django-spec-agents/compare/v0.0.0...v0.1.0
