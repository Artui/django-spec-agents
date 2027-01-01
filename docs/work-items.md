# Work items

A **work item** is one piece of work for one [named agent](named-agents.md), on behalf of a
person or as a [duty of its own](#a-standing-duty). It is a row you own: whom it is for, what to do, where it stands and the thread it
runs in. A queue of yours runs it, with no browser attached, and its report comes back to the
conversation that asked.

Every item carries a **chain**: the agent first, then whoever handed it the work, and the person
it is for last. A spec runs only where every link may run it, so handing work on can narrow what
may be done and never widen it. This page needs the `[specs]` extra, and child sessions and
standing duties the `[harness]` extra too.

## Declare the model

Subclass `AbstractWorkItem` and name your agents and your queue:

```python
from django_spec_agents.work_items import AbstractWorkItem, WorkQueue


class WorkItem(AbstractWorkItem):
    @classmethod
    def named_agent_model(cls):
        return NamedAgent

    @classmethod
    def work_queue(cls):
        return WorkQueue(firing_queue, "run_work_item", max_chain_length=4)
```

| Field | What it holds |
| --- | --- |
| `agent`, `agent_id` | the named agent's handle, and the configuration it was queued for |
| `chain`, `requester_id` | the `[kind, identifier]` pairs, and the person's id from the last one, or the steward's in a standing duty |
| `task` | what the agent is asked to do |
| `source` | `chat`, `routine`, `agent` or `host` |
| `state`, `reason` | where it stands, and why it was refused, could not be checked, [failed](#when-a-run-fails) or [lost its worker](#when-a-worker-dies) |
| `started_at` | when a worker took it |
| `cancel_requested_at` | when its run was asked to stop |
| `thread_id` | the thread it runs in, under the scope `agent_id` |
| `parent_thread_id`, `parent_scope` | the thread its report goes to, when there is one |
| `budget` | an amount in dollars, for you to read; [turn on `enforce_budget`](#hold-the-work-to-its-budget) to hold the work to it |
| `dedupe_key` | yours, to queue a thing once |
| `created_at` | when it was queued |

`state` follows the item to the first stop of its run: `queued`, `running`, then `done`,
`waiting`, `failed` or `cancelled`, or `refused` when no run started. The runs after a `waiting`
one belong to your transport, so read the thread's run state for those. An item that has ended
keeps how it ended. [When its end is recorded](#when-an-items-end-is-recorded) says at what moment
`running` stops.

With `django_spec_agents` in `INSTALLED_APPS`, `manage.py check` refuses a concrete model that
brings no named agent model (`django_spec_agents.E008`) or no queue (`E009`), or that [enforces budgets](#hold-the-work-to-its-budget) and has
nowhere to count them (`E011`). A `Meta` of your
own should inherit `AbstractWorkItem.Meta`, which holds the constraint behind `dedupe_key`.

### Settings

| `WorkQueue` field | Default | What it sets |
| --- | --- | --- |
| `queue` | required | your `FiringQueue`, the one [routines](routines.md) use |
| `spec_name` | required | the name that queue's registry holds the spec below under |
| `max_chain_length` | `4` | how many **agents** one piece of work may pass through |
| `enforce_budget` | `False` | whether an item's `budget` [stops its runs](#hold-the-work-to-its-budget) |

People are not counted by `max_chain_length`. Work that would pass it is refused and not queued,
whichever way it was handed on.

### Hold the work to its budget

By default `budget` is only a value you read. To have it stop the work, turn it on for the queue, and
give the named agent model a [spend store](named-agents.md#its-charter):

```python
from decimal import Decimal

from django_spec_agents.contrib.store.default_spend_store import DefaultSpendStore


class NamedAgent(AbstractNamedAgent):
    ...

    @classmethod
    def spend_store(cls):
        return DefaultSpendStore()


class WorkItem(AbstractWorkItem):
    ...

    @classmethod
    def work_queue(cls):
        return WorkQueue(firing_queue, "run_work_item", enforce_budget=True)


enqueue_work(WorkItem, "triage", "Sort the inbox.", [("user", ana.pk)], budget=Decimal("2.50"))
```

**A budget covers the item's whole work, not one run.** Its first run and every later run of its
thread count against one total: one after an approval, one a reply wakes, and one the person types.
An agent run inside one of them counts too.

**The agent's own amounts still hold.** `charter_run_usd` starts again with each run and the budget
does not, so a run may spend the lower of `charter_run_usd` and what the thread's earlier runs left
of the budget. With a budget of $10 and a `charter_run_usd` of $4, a first run that spends $3 leaves
$7, so the next may spend $4. Once $8 is spent, the next may spend $2. An item with no budget has
only the agent's amounts.

A run that reaches the budget is ended at its next request to the model. On the item's first run the
item is `failed`, with the `reason` "This work spent its budget. Part of it may have been done.", and
the parent thread gets a report with the outcome `budget`. A later run ends the same way and its
parent is told, but the item keeps the state its first run gave it. Mind these:

- **The request that crosses the amount is still paid**, and a model with no known price counts as
  nothing, as with [spend limits](policy.md#spend-limits). If it was the run's last request, the run
  ends well and the next one is refused at once.
- **The budget is fixed when the item's first run starts.** An item still queued when you turn this on
  is held to its budget. One that has started keeps what it started with: changing its `budget`, or
  the setting, changes nothing for its thread.
- **Work handed on has a budget of its own**, or none. It does not draw on the budget of the work
  that handed it on, and `delegate_to` and child sessions set none.
- **A budget of zero or less** refuses the item.
- **In a standing duty** a run ended by the budget counts as a failed one for
  `charter_max_failures`, and does not disable the agent at once as the agent's own amounts do. A run
  refused before its first request does not count.
- **Turn it on once every process runs 0.78 or later.** An older one does not count its runs, and when
  it wakes a thread it saves the lineage without the budget, so the thread's later runs have none.
- **Every worker must share the store.** `DefaultSpendStore` keeps one row per item it counted, which
  never expires.

It needs the `[harness]` extra. With `enforce_budget` on and no `spend_store()`, `manage.py check`
reports `django_spec_agents.E011`.

## Run them

Register the spec with the registry your worker reads:

```python
from django_spec_agents.work_items.run_work_item import run_work_item

registry.register(
    "run_work_item", run_work_item(WorkItem, runner, timeout=600.0, queue=inbound_queue)
)
```

`runner` is your transport's [`HeadlessRunner`](reference/persistence.md#headlessrunner) and
`queue` the [inbound queue](child-sessions.md#delivery) of your child sessions. The package
depends on no task library: `FiringQueue` is the seam.

The worker trusts nothing from when the item was queued. It refuses a chain that names someone and
has no person at its end, looks up every link again, and asks the agent's `can_delegate` again. A steward who
was deactivated, or for whom `steward_valid` now answers `False`, therefore stops every item
still queued. A refused item becomes `refused`, no run starts, and its parent thread gets a
`failed` report with the reason. A check that breaks, on a malformed chain or a policy that
raises, leaves the item `failed` with a `reason` and tells the parent too.

The run goes into the item's thread and acts as the chain. When a tool needs an approval it
parks, and the person answers it in that thread, as with a routine. When it settles, the report
arrives in the parent thread as a child session's does.

### When an item's end is recorded

An item leaves `running` when **its own run stops**, before its parent thread is told. The job that
ran it may go on for longer: a runner may return only once the runs started inside that run have
ended too, such as the parent's reply to the report, as django-ag-ui's does from 0.124.0. Meanwhile
the item already says how it ended, so a sweep for [lost workers](#when-a-worker-dies) leaves it
alone and a second delivery presents its end.

What the runner returns or raises at last replaces that record. An item whose run completed and
whose thread then could not be saved is `failed` in the end. An item that something else changed
since keeps that state, as does one that was cancelled or settled before its run stopped.

A link of the chain can lose access between the worker's checks and the run's first step.
`act_as_stored_chain` then refuses the run before it begins, and the same order holds: the item is
`failed`, then the parent is told, once. If the runner then raises, or says the run failed, the
item keeps the `reason` the refusal gave it. An item that a sweep had settled by then, or that was
`cancelled`, keeps its state, and the refusal sends no report of its own. The parent then hears only
from that sweep, so give `settle_stranded_work` the same `queue`.

A runner can also return, or raise, while the run it started still waits to begin. What the runner
said is then the item's end. For a `failed` one the job tells the parent, as for any
[run that never began](#when-a-run-never-began), and that run, stopped or refused later, tells
nothing more. A run that begins before that end is written is not stopped: it tells the parent how
it ended and the job sends nothing, though the item may still be `failed`, with a `reason` that
says none of it was done. If that run is cancelled, as when the worker's event loop closes behind
the job, the parent is told nothing. For `done` and `cancelled` the parent is told if that run is
refused later.

In two cases the parent is told first and the item is `failed` only once the runner returns, so a
sweep in between can still tell the parent twice:

- **The record could not be written.** The log says so.
- **Your runner calls `act_as_stored_chain` outside the context of its `run_to_first_stop` call**, as
  in another process. A task or a `sync_to_async` call started inside it is in that context. Outside
  it, the job cannot see a refusal there and takes the run for one that never began: when the runner
  then raises, or says the run failed, the parent is told twice, with no sweep.

A refused item, one whose checks raised and one whose run never began are recorded at once, then
the parent is told. The worker's event loop may close right behind that, so when `queue` is a
[`WakingInboundQueue`](child-sessions.md#waking-on-every-message) the parent's reply is run to its
first stop before the job ends, for at most the `timeout` of that queue and whatever the runner
waits for besides. The same goes for `settle_stranded_work`. A parent parked on a question whose answer
was already waiting resumes with that answer first, and reads the report in a run of its own right
after, so the job then lasts for up to two such runs. Two cases differ:

- **A runner that hands its runs to a worker**, with a true `queued` attribute as django-ag-ui's has
  when it is given a `queue`, enqueues the reply instead, and nothing waits for it.
- **An inbound queue of your own that wakes threads** and is no `WakingInboundQueue` has to finish
  the reply itself, with the runner's `run_to_first_stop` in place of `start`.

### When a run fails

The item becomes `failed`, its `reason` says which kind of failure it was, and the error is raised
to the worker, whose log has the rest:

| What happened | What `reason` says |
| --- | --- |
| `ImproperlyConfigured` or an `ImportError`, such as a missing extra | the server is not set up for this work, and the error's class |
| `TimeoutError`, or a run that stopped as `timed_out` | it ran out of time |
| the [budget](#hold-the-work-to-its-budget) was spent | the work spent its budget |
| any other error | the error's class, such as `ValueError` |
| the worker's task was cancelled | it was stopped before it ended |
| the runner says the run failed, and raises nothing | the run failed |

The error's own text is never in `reason`, because the person who reads it may not be allowed to see
what it holds. The report to the parent thread is different: where the run itself raises an error,
that report does carry the error's text, for the parent agent. If `reason` cannot be written, the
log says so, the run's own error is still raised, and the item is settled as one whose worker died.

### When a run never began

Your runner can raise before it builds the run, as django-ag-ui's does with
`HeadlessThrottledError` when a mount's `headless_throttle` refuses it, or say the run failed
without having run it. No run is there to report to the parent thread, so the job does, once. The
report is the item's `reason`, which ends "None of it was done." where a run that began says "Part
of it may have been done.", and holds none of the error's text.

- **The work is not tried again**, after a throttle's `retry_after` or otherwise. The item stays
  `failed`: queue new work if you want it.
- **A cancelled worker tells no one**, nor does anything else that is no `Exception`.
- **An item that was cancelled or settled meanwhile** keeps its state, and the job sends nothing.
- **A run that fails while it is being prepared is not reported to the parent**, as when a
  capability's or a toolset's `for_run` raises, or a capability mounted on the agent itself raises
  in `wrap_run` before calling its handler: the item is `failed` and its `reason` says that part of
  it may have been done.

### When a worker dies

A worker that is killed, or runs out of memory, cannot record how its item ended. The item stays
`running` and its parent thread hears nothing. Settle such items from your scheduler, every few
minutes, with the `timeout` and `queue` you gave `run_work_item`:

```python
from django_spec_agents.work_items.settle_stranded_work import settle_stranded_work

settled = settle_stranded_work(WorkItem, timeout=600.0, queue=inbound_queue)
```

An item that has been `running` for a minute longer than `timeout` becomes `failed` with a
`reason`, and its parent thread gets one `failed` report, however many sweeps race for it. The
sweep waits for the reply that report wakes, as
[above](#when-an-items-end-is-recorded), so allow it that time. It never runs an item again, since part of the work may have been done: read the thread, then
queue new work if you want it. `manage.py run_due_routines` does not call it, as it knows neither
value. Mind these:

- **An item that was already `running` when you added `started_at` is left alone**, since nothing
  says when it began. Set its `state` yourself.
- **The parent is not told when its person may no longer act**, as after a deactivation. The item
  is settled and the log says so.
- **A run can outlive the settling**, if your runner does not hold it to `timeout`. The item stays
  `failed`. The run's own report still reaches the parent after the `failed` one, because it says
  what was really done. A run that had not taken its first step is stopped instead.
- **A report that is lost after the item's end was recorded is not sent again.** The item says how
  it ended, so no sweep settles it. This happens when the worker is killed between the two, when a
  deadline or a cancel stops a refused run there, or when the inbound queue refuses the report,
  which the log says. Read the item's `state` and `reason`.
- **A worker killed in the moment between its run's end and the record of it** leaves the same
  `running` row, so that item is settled as `failed` too. Its thread shows what happened.

**A queue that delivers an item twice does not run it twice.** The second delivery presents how the
item ended: `completed`, `cancelled`, or `error` for one that failed or was refused. Past the limit
above it settles the item first. While the first run may be alive, or waits for an answer, there is
no end to present: it raises `WorkRefusedError` with the code `started` and changes nothing.

### Every run of the thread

The item's lineage, with its chain, is saved on the thread. Every run of it must act as that
chain: the first, one the person types, a resume after an approval, a wake. The runner does two
things on each run, after it claims the thread and before `agent.run`:

```python
from django_spec_agents.child_sessions.act_as_stored_chain import act_as_stored_chain

deps = await act_as_stored_chain(
    deps,
    conversation,
    agent_id="research",
    queue=inbound_queue,
    principals=WorkItem.principal_resolvers(),
)
capabilities = child_lineage_for(
    conversation, agent_id="research", owner=str(user.pk), queue=inbound_queue
)
result = await agent.run(prompt, deps=deps, capabilities=capabilities, ...)
```

Call both for **every** thread, one with no parent included: work a host enqueued may have none.
Both do nothing for a thread that stores no lineage.

`act_as_stored_chain` looks every link up again and returns deps with the `principal` and the
`chain` set. It refuses with `PrincipalUnavailable` when the user is not the person the chain works
for (the steward, in a standing duty), when the deps already act as someone the chain leaves out, and when a link may no longer act,
so an approval given after the steward left starts nothing. For that last one the thread's parent
gets a `failed` report first, and on the item's first run
[the item's end is recorded before that](#when-an-items-end-is-recorded). A thread with a chain and
no `principals=` raises `ValueError`.

It has to come before the run. pydantic-ai prepares all of a run's capabilities at once, so a
memory capability picks its namespace before any other capability could change the deps, and it
would pick the person's. `child_lineage_for` therefore only adds a guard, `ActingChain`: a run
whose deps do not already act as exactly the stored chain is refused with `ImproperlyConfigured`
before its first step.

A thread id with no conversation may belong to an item that is still queued. Never run one as the
person: look for it among your items' `thread_id` first. `wake_thread` starts nothing for one when
it is [passed the mount's `conversations`](child-sessions.md#waking-a-thread), and wakes it as
the person when it is not. Unlinking a thread from its parent
keeps its chain.

## Hand work on

### From your own code

```python
from django_spec_agents.work_items.enqueue_work import enqueue_work

item = enqueue_work(WorkItem, "triage", "Sort today's inbox.", [("user", ana.pk)])
```

The chain is whom the agent works for, nearest first: a person, or the `AgentDeps.chain` of a
named agent's run. The agent goes in front of it. `parent=` names the person's thread that gets
the report, and `dedupe_key=` makes a second call for the same agent and chain return the first
item. The key is held per agent and person, so a call that reuses it through another chain is
refused rather than answered with work that acts as someone else. It is an ordinary function:
call it from your write path or an event handler you wire.

It raises `WorkRefusedError`, and queues nothing, for one of these. `refused` holds the code and
`reason` a sentence a model can read:

| `refused` | Why |
| --- | --- |
| `chain` | the chain names someone, and no person is at its end |
| `charter` | the chain is empty, and the agent's charter permits no tool |
| `max_chain_length` | the work would pass through too many agents |
| `principal` | the agent, or someone in the chain, may not act now, or is of a kind your `principal_resolvers()` does not know |
| `agent` | the agent runs another configuration than the `agent_id` asked for |
| `can_delegate` | the agent's policy refuses work from this chain |
| `dedupe_key` | the key names work for this agent and person through another chain |

**Never put a bot's user row in a chain as `("user", pk)`.** The kind `"user"` means a person: a
bot named that way satisfies the rule that someone is there to answer for the work, and may
read its thread. Name an agent `("agent", handle)`.

### A standing duty

An empty chain queues work that no person asked for, which the agent does within its
[charter](named-agents.md#its-charter):

```python
item = enqueue_work(WorkItem, "triage", "Flag the invoices that are overdue.", [])
```

The chain is then the agent alone, and its **steward** stands where the person would: the thread
is theirs, they answer its approvals, `parent=` is a thread of theirs and `requester_id` is their
id. Every spec asks about the agent only, not about them, but the run's request
[is theirs](named-agents.md#its-charter). `can_delegate` is not asked,
since no one hands the work on. The worker looks the agent up and reads its charter again, and
refuses the item when the charter permits nothing any more or the agent has another steward.
A thread that parked before the steward changed is refused too, so queue the duty again.

An agent in a duty hands no work on: `delegate_to` and child sessions need a person.

**Never pass an empty chain for work a person asked for.** It drops their permissions from every
check, and leaves only the charter.

### From a chat

`DelegationToolset` gives a mount one tool, `delegate_to(handle, task)`:

```python
from django_spec_agents.work_items.delegation_toolset import DelegationToolset

toolsets = [DelegationToolset("support", work_items=WorkItem)]
```

It is offered only when the run's `AgentDeps.mentioned_agents` names someone. Your transport
fills that field with the handles the person mentioned, once it has resolved each one with
`can_mention`. An empty field offers no tool, and a handle that is not in it is refused.

The tool returns a `ChildSessionReceipt`: the new thread's `agent_id` and `thread_id`, a `run_id` of
`None`, and the `handle` the work went to. An agent with a name of its own also has its `shown_name`
there. When a person changes the handle while approving the call,
the stored call still holds the one the model proposed, so a client that shows who got the task reads
`handle` from the receipt. A receipt stored before 0.67.0 has no `handle`; use the call's then.

Work handed on from a child session keeps that child's bounds. A tool its parent gated asks for
approval in the new thread too, and when the child was held to its parent's tools, so is the work.

### From a named agent's child session

[Child sessions](child-sessions.md#in-a-named-agents-run) started by a named agent are work items
as well.

## Who reads the thread

A thread belongs to the person at the end of the chain, or to the steward in a standing duty. To open it to the others who answer for
it, tell the store which model your agents are:

```python
store = DefaultConversationStore(scope="support", agent_model=NamedAgent)
```

`load` then also answers every person in the thread's chain, and the steward of the agent it runs
as, while `steward_valid` holds and the agent's `agent_id` is still the store's `scope`. The
agent's own identity is never a reader. This widens opening a thread by its id and nothing else:
lists, `exists`, saving, renaming, deleting and claiming a run stay the owner's, and so do the
attachments.

The steward is found by handle, not by row. A new agent given a deleted or renamed agent's handle,
on the same `agent_id`, opens the old agent's threads to the new steward, and sets whom those
threads act as when they run again. Do not reuse a handle, or delete its threads first.

**Reading is not running.** A run of the thread by anyone but the person it works for is refused
before its first step, with the kernel's `PrincipalUnavailable`. Without `agent_model`, the
default, only the owner opens it.
