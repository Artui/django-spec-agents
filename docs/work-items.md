# Work items

A **work item** is one piece of work for one [named agent](named-agents.md), on behalf of a
person. It is a row you own: whom it is for, what to do, where it stands and the thread it
runs in. A queue of yours runs it, with no browser attached, and its report comes back to the
conversation that asked.

Every item carries a **chain**: the agent first, then whoever handed it the work, and the person
it is for last. A spec runs only where every link may run it, so handing work on can narrow what
may be done and never widen it. This page needs the `[specs]` extra, and child sessions the
`[harness]` extra too.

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
| `chain`, `requester_id` | the `[kind, identifier]` pairs, and the person's id from the last one |
| `task` | what the agent is asked to do |
| `source` | `chat`, `routine`, `agent` or `host` |
| `state`, `reason` | where it stands, and why a worker refused it |
| `thread_id` | the thread it runs in, under the scope `agent_id` |
| `parent_thread_id`, `parent_scope` | the thread its report goes to, when there is one |
| `budget` | an amount in dollars, for you to read: **nothing in the package enforces it** |
| `dedupe_key` | yours, to queue a thing once |
| `created_at` | when it was queued |

`state` follows the item to the first stop of its run: `queued`, `running`, then `done`,
`waiting`, `failed` or `cancelled`, or `refused` when no run started. The runs after a `waiting`
one belong to your transport, so read the thread's run state for those.

With `django_spec_agents` in `INSTALLED_APPS`, `manage.py check` refuses a concrete model that
brings no named agent model (`django_spec_agents.E008`) or no queue (`E009`). A `Meta` of your
own should inherit `AbstractWorkItem.Meta`, which holds the constraint behind `dedupe_key`.

### Settings

| `WorkQueue` field | Default | What it sets |
| --- | --- | --- |
| `queue` | required | your `FiringQueue`, the one [routines](routines.md) use |
| `spec_name` | required | the name that queue's registry holds the spec below under |
| `max_chain_length` | `4` | how many **agents** one piece of work may pass through |

People are not counted by `max_chain_length`. Work that would pass it is refused and not queued,
whichever way it was handed on.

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

The worker trusts nothing from when the item was queued. It refuses a chain with no person at
its end, looks up every link again, and asks the agent's `can_delegate` again. A sponsor who
was deactivated, or for whom `sponsor_valid` now answers `False`, therefore stops every item
still queued. A refused item becomes `refused`, no run starts, and its parent thread gets a
`failed` report with the reason.

The run goes into the item's thread and acts as the chain. When a tool needs an approval it
parks, and the person answers it in that thread, as with a routine. When it settles, the report
arrives in the parent thread as a child session's does.

### Every later run of the thread

A run that resumes the thread must act as the chain too. The item's lineage is saved on the
thread, and the runner rebuilds the bounds from it, given your resolvers:

```python
capabilities = child_lineage_for(
    conversation,
    agent_id="research",
    owner=str(user.pk),
    queue=inbound_queue,
    principals=WorkItem.principal_resolvers(),
)
```

Call it for **every** thread, one with no parent included: work a host enqueued may have none. A
thread with a chain and no `principals=` raises `ValueError`, because its run would otherwise go
on as the person alone. The chain is looked up again as each run starts, so an approval given
after the sponsor left starts nothing. Unlinking such a thread from its parent keeps its chain.

## Hand work on

### From your own code

```python
from django_spec_agents.work_items.enqueue_work import enqueue_work

item = enqueue_work(WorkItem, "triage", "Sort today's inbox.", [("user", ana.pk)])
```

The chain is whom the agent works for, nearest first: a person, or the `AgentDeps.chain` of a
named agent's run. The agent goes in front of it. `parent=` names the person's thread that gets
the report, and `dedupe_key=` makes a second call for the same agent and person return the first
item. It is an ordinary function: call it from your write path or an event handler you wire.

It raises `WorkRefusedError`, and queues nothing, for one of these. `refused` holds the code and
`reason` a sentence a model can read:

| `refused` | Why |
| --- | --- |
| `chain` | no person is at the end of the chain |
| `max_chain_length` | the work would pass through too many agents |
| `principal` | the agent, or someone in the chain, may not act now |
| `agent` | the agent runs another configuration than the `agent_id` asked for |
| `can_delegate` | the agent's policy refuses work from this chain |

**Never put a bot's user row in a chain as `("user", pk)`.** The kind `"user"` means a person: a
bot named that way satisfies the rule that someone is there to answer for the work, and may
read its thread. Name an agent `("agent", handle)`.

### From a chat

`DelegationToolset` gives a mount one tool, `delegate_to(handle, task)`:

```python
from django_spec_agents.work_items.delegation_toolset import DelegationToolset

toolsets = [DelegationToolset("support", work_items=WorkItem)]
```

It is offered only when the run's `AgentDeps.mentioned_agents` names someone. Your transport
fills that field with the handles the person mentioned, once it has resolved each one with
`can_mention`. An empty field offers no tool, and a handle that is not in it is refused.

### From a named agent's child session

[Child sessions](child-sessions.md#in-a-named-agents-run) started by a named agent are work items
as well.

## Who reads the thread

A thread belongs to the person at the end of the chain. To open it to the others who answer for
it, tell the store which model your agents are:

```python
store = DefaultConversationStore(scope="support", agent_model=NamedAgent)
```

`load` then also answers every person in the thread's chain, and the sponsor of the agent it
runs as while `sponsor_valid` holds. The agent's own identity is never a reader. This widens
opening a thread by its id and nothing else: lists, `exists`, saving, renaming, deleting and
claiming a run stay the owner's, and so do the attachments.

**Reading is not running.** A run of the thread by anyone but the person it works for is refused
before its first step, with the kernel's `PrincipalUnavailable`. Without `agent_model`, the
default, only the owner opens it.
