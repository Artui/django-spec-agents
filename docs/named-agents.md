# Named agents

An ordinary run acts as the person in front of it: its tools run with that person's
permissions, and its memory is theirs. A **named agent** is a persistent participant with an
identity of its own. It has a handle, a configuration it runs, a principal it acts as, a
memory, and a **steward**, the person who answers for it.

It never gains anything from the person it works for, nor they from it: a spec runs only
where **both** may run it. The package ships no user interface and assumes no user model.

## Declare one

Subclass `AbstractNamedAgent`, add the `steward` foreign key, and return the policy and the
identities:

```python
from django.conf import settings
from django.db import models

from django_spec_agents.named_agents import AbstractNamedAgent


class NamedAgent(AbstractNamedAgent):
    steward = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)

    @classmethod
    def agent_policy(cls):
        return TeamAgents()

    @classmethod
    def identity_resolver(cls):
        return BotAccounts()
```

| Field | What it holds |
| --- | --- |
| `handle` | the unique name it is addressed by: lowercase letters, digits, `-` and `_`, at most 64 characters, starting with a letter or a digit. `save()` refuses any other |
| `name`, `description` | what people read about it, both optional, at most 120 and 300 characters: see [What people read](#what-people-read) |
| `instructions` | what the model is told in every run of it, optional, at most 20,000 characters: see [Its instructions](#its-instructions) |
| `agent_id` | the configuration it runs, one of yours; many named agents may share it |
| `identity_key` | what your identity resolver looks its principal up by |
| `enabled`, `paused_reason` | whether it may act, and why not |
| `charter_tools`, `charter_run_usd`, `charter_day_usd`, `charter_max_failures` | what it may do and spend: see [Its charter](#its-charter) |
| `charter_failures` | how many of its own duties failed in a row; the package counts it |

The handle keys the agent's memory, which outlives it: see [Its memory](#its-memory).

With `django_spec_agents` in `INSTALLED_APPS`, `manage.py check` refuses a concrete model
that brings no policy (`django_spec_agents.E005`), no identity resolver (`E006`) or no
`steward` (`E007`), and one whose policy still has [the old `sponsor_valid`](#coming-from-sponsor)
(`E012`).

### What people read

`agent.shown_name()` is the agent's `name`, or its `handle` where the name is blank. Use it
wherever a person reads which agent this is, and show `description` beside it for what the agent
does. This package prints the name in two places: the receipt of a task handed to the agent, and the
[reports and questions](child-sessions.md#marking-what-no-user-wrote) the agent sends back. Each
has the handle beside it. An agent with no name of its own is not named there. A `shown_name()` that
raises, or is `async`, is logged, and the receipt or report goes out without the name.

Override it to word the name your way:

```python
class NamedAgent(AbstractNamedAgent):
    company = models.CharField(max_length=80)
    ...

    def shown_name(self):
        return f"{super().shown_name()} ({self.company})"
```

**The name addresses nothing.** A mention, memory, spending and work items go by the handle, and
your policy is asked about the agent whatever it is called. Two agents may have one name, and a
name may read like another agent's handle, so show the handle too where a person picks one.

**Your own `name` or `description` wins**, whatever its type: a field or property in your class, or
in a base listed before `AbstractNamedAgent`. Without a value, `None` included, the handle is
shown. Set `name = None` in the class to have no such field.

### Its instructions

Two agents on one configuration differ by their `instructions`. The model gets them in every run the
agent makes, for a person or as a [standing duty](#its-charter): a mention, a work item, a routine
and each run of a child session. They come after the `instructions` of your `AgentConfig`, once,
behind a sentence that says they are the agent's own and add to those above.

```python
agent.instructions = "Answer in French. Sort invoices by due date."
agent.full_clean()
agent.save()
```

**They grant nothing.** Permission checks, approvals and the charter answer as they do without them.

- **A change counts from the next run.** A run under way keeps the text it began with.
- **Only the agent that acts brings its own.** Where one agent hands work to another, the run has the
  instructions of the one that does the work, the first in the chain, and not those of the agent it
  works for.
- **Put no secret in them.** The agent may repeat them to anyone who talks to it.
- **`save()` does not check their length**, as with a name: `full_clean()` and a form do.
- **Your own `instructions` wins here too**, and its text is sent: rename a field of that name that
  holds something else, such as notes for your team. A value that is not a `str` is not sent.

Override `instructions_intro()` to word the sentence before them, such as to translate it. Blank sends
none. It is not scanned, so put no text in it that a user writes:

```python
class NamedAgent(AbstractNamedAgent):
    ...

    def instructions_intro(self):
        return "The team that owns this agent adds to the above:"
```

**To scan them, give your policy a `scanner`**, the one a
[skill policy](skills.md#scanning-what-users-write) takes, such as pydantic-ai-harness's `ArtifactScanner`:

```python
from pydantic_ai_harness.artifact_scanning import ArtifactScanner


class TeamAgents:
    scanner = ArtifactScanner()
    ...
```

Each run scans the text first. Flagged text is left out, the run goes on without it, and a warning in
the log of `django_spec_agents.named_agents.utils` names the agent and what was found, without quoting
the text. `save()` and `full_clean()` do not scan, so an agent whose text is flagged can still be
disabled. A scanner whose `scan` is async is refused with `ImproperlyConfigured`, and no run starts.

### The policy

`NamedAgentPolicy` has five methods and no defaults, because each is a decision about your
own access rules:

| Method | Answers |
| --- | --- |
| `visible(request)` | which agents the caller sees |
| `can_mention(request, agent)` | whether they may have it work for them |
| `can_delegate(chain, agent)` | whether those acting, the actor first, may hand it work |
| `can_write(request, agent)` | whether they may create, edit, disable or delete it |
| `steward_valid(agent)` | whether its steward may still answer for it |

The package asks `steward_valid` itself, each time an agent is resolved, and `can_delegate` when
work is queued for an agent and again when a worker takes it. The functions that
[create and edit agents](#let-people-create-and-edit-them) ask `can_write`. Ask `visible` and
`can_mention` in the views you build, before you call anything below.

### Whom it acts as

`identity_resolver()` returns an `AgentIdentityResolver`, whose one method,
`principal_for(agent)`, turns `identity_key` into the object your permission checks are
asked about: a service account, an API client, a user row. Nothing requires a user:

```python
class BotAccounts:
    def principal_for(self, agent):
        return BotAccount.objects.get(key=agent.identity_key)
```

When plain users are what your checks read, the opt-in
`django_spec_agents.contrib.agent_users` app has a profile for them. Add it to
`INSTALLED_APPS`, migrate, call `create_agent_user(identity_key)` for each agent, and return
`AgentUserResolver()`. It makes the user and the profile, and answers the profile, an `AgentUser`:

```python
from django_spec_agents.contrib.agent_users.create_agent_user import create_agent_user

account = create_agent_user("triage")
account.user.groups.add(readers)
```

The user has no usable password, no permission, and is neither staff nor superuser, whatever you
pass: what the agent may do is what you grant that user afterwards. `identity_key` is its username.
Keyword arguments are set on the user, for a user model that needs more. Where people sign in by
email, pass `email=...`; `ImproperlyConfigured` says so if you do not. A user who has the username
already is never taken over: the call raises `IntegrityError`.

## Let people create and edit them

Five functions write an agent under your policy. Call them from your own views:

```python
from django_spec_agents.named_agents import (
    AgentLimits,
    NamedAgentDraft,
    create_named_agent,
    disable_named_agent,
    enable_named_agent,
    set_agent_limits,
    update_named_agent,
)

draft = NamedAgentDraft("Weekly report", "Sums up the week.", "Be brief.")
agent = create_named_agent(NamedAgent, request, draft, agent_id="support")
agent = update_named_agent(request, agent, draft)
agent = set_agent_limits(request, agent, AgentLimits(run_usd=None, day_usd=Decimal(5), tools=[]))
agent = disable_named_agent(request, agent)
agent = enable_named_agent(request, agent)
```

Each asks `can_write` about the row as it is stored and again about the result, and answers the saved
agent. The one you pass only names the row, which is read again under a lock. Each writes its own
fields and no other, so an edit made from an old copy never turns a paused agent on, nor clears why
it was paused. Where your model leaves out `name`, `description` or `instructions`, pass `""` for it: a
text it has no field for is refused.

| Raised | When |
| --- | --- |
| `PermissionDenied` | your policy refuses |
| `ValidationError` | a value is refused; `message_dict` names the field. Flagged `instructions` are refused too, if your policy has a `scanner` |
| `ImproperlyConfigured` | your policy or your identities are at fault, such as an `async` hook: a message for you, not for the person |
| the model's `DoesNotExist` | the row is gone |

### What your policy adds

Without these methods nobody creates an agent or sets its limits, and the rest works:

| Method | Protocol | Does |
| --- | --- | --- |
| `new_agent(request)` | `NamedAgentCreating` | answers an unsaved agent with your own columns, its steward and its first ceilings, or `None` where the caller may create none. A page may call it to learn whether to offer New, so give it no side effects |
| `provision(request, agent)` | `NamedAgentProvisioning` | makes the account it acts as, and sets `agent.identity_key` |
| `can_set_limits(request, agent)` | `NamedAgentLimiting` | whether the caller may set what it spends and may use unasked, asked as well as `can_write` |
| `after_write(request, agent, change)` | `NamedAgentRecording` | records who changed it, once the write is committed. `change` is `created`, `updated`, `limited`, `enabled` or `disabled` |

```python
class TeamAgents:
    def new_agent(self, request):
        return NamedAgent(team=request.user.team, steward=request.user, charter_day_usd=5)

    def provision(self, request, agent):
        account = create_agent_user(agent.handle)
        account.user.groups.add(request.user.team.readers)
        agent.identity_key = account.identity_key

    def can_set_limits(self, request, agent):
        return request.user.is_staff

    def after_write(self, request, agent, change):
        AgentLog.objects.create(by=request.user, handle=agent.handle, change=change)
```

All four are plain `def`s. An `async` `new_agent` or `provision` is refused with
`ImproperlyConfigured`, and an `async` `can_set_limits` or `can_write` is a no. What `after_write`
raises is logged by Django and undoes nothing. Inside a transaction of yours, such as
`ATOMIC_REQUESTS`, it is called when that one commits. A write with nothing to do, such as disabling
an agent that is off, does not call it.

### What a new agent is

- **Its handle is made for it**: the name in handle form and a random ending, such as
  `weekly-report-7f3a9c21b04e`, or `agent-7f3a9c21b04e` for a name with no letter a handle takes. Two
  agents may have one name. Since a handle keys memory and spending, let nobody type one. The ending is
  long so that no new agent gets the handle of a deleted one, and with it the old agent's memory. A
  handle that `new_agent` sets is kept, and refused if another agent has it: a deleted one's is not
  noticed.
- **It can run, or it is not saved.** The agent and the account `provision` makes are saved in one
  transaction, so an error in `provision` leaves neither. This holds where both are in one database.
  If `identity_resolver()` then finds no account that may act, nothing is saved and
  `ImproperlyConfigured` says what to add. Have the resolver read where you write: a replica does not
  have the account yet. `AgentUserResolver` does. An agent whose `new_agent` names an account that
  exists needs no `provision`.
- **Someone answers for it.** An enabled agent whose steward `steward_valid` refuses is not created.
- **It does nothing unasked.** Its `charter_tools` are empty, whatever `new_agent` put there, until
  `set_agent_limits` names some. Asked by a person, it does what both may do.

### Turning one off and on

Turning an agent off checks none of its texts, so one whose instructions are flagged or too long can be
turned off. Turning it on clears `paused_reason`. If nobody may answer for it, that raises a
`ValidationError` whose `error_dict["enabled"][0].code` is `needs_steward`, also where the agent is on
already. Ask the person whether they will, and call
`enable_named_agent(request, agent, answer_for_it=True)`, which makes them the steward if `steward_valid`
agrees. A steward who may still answer is never replaced.

A ceiling in `AgentLimits` needs `spend_store()`: without one, every run of the agent is refused.
`set_agent_limits` does not check that a tool exists.

## Run as one

`act_as_named_agent` turns the run's deps into the agent's. It needs the `[specs]` extra and
is imported from its module:

```python
from asgiref.sync import sync_to_async

from django_spec_agents import AgentDeps
from django_spec_agents.named_agents.act_as_named_agent import act_as_named_agent

if not NamedAgent.agent_policy().can_mention(request, agent):
    raise PermissionDenied
deps = await sync_to_async(act_as_named_agent)(AgentDeps(user=ana), NamedAgent, "triage")
```

The copy has the same `user`, the person it works for, and two fields an ordinary run leaves
empty:

- `principal`, the kernel's `ActingFor`: the agent first, the person last;
- `chain`, the same links as `("agent", "triage")` and `("user", "7")`, which is what a queue
  can carry.

Deps that already act through a chain keep every link, and the new agent goes in front, so
work handed from one agent to another can only narrow what may be done.

`SpecToolset` runs every spec as `principal`. The kernel then asks each permission check
about one link at a time, and all must pass. Services, selectors and conditions receive the
whole `ActingFor` as `user`. A `get_user` of your own must answer with `ctx.deps.principal`
here: an answer that is not an `ActingFor` raises `ImproperlyConfigured`.

**`request.user` and `view.request.user` are the `ActingFor` too** in such a call, and it is
not a user. `request.user.is_staff` does not deny: it raises `AttributeError`. A check that
defaults a missing attribute, such as `not getattr(request.user, "is_banned", False)`, passes
for the whole chain. Such a check must read its `principal`, one link at a time. Session
data, a user the request had already cached, the `HttpRequest` a DRF request wraps, a method or
property of the view that reads `self.request`, a `request` or `view` that `call_seeds` returns,
and your own `call_context` entries still name the person.

A tool you registered yourself with `@tool` reads `ctx.deps.user`, which stays the person:
check `ctx.deps.principal` there when the agent's own rights matter.

The [MCP bridge](integrations.md#mcp-an-mcp-registry-as-a-toolset) asks both in the same way for
each call. It leaves out of the listing what either may not use only where
that server filters its listings by permissions, as
`SPEC_MCP["FILTER_LISTINGS_BY_PERMISSIONS"]` sets.

A child session it starts is another named agent's, with that agent in front of the chain: see
[Child sessions](child-sessions.md#in-a-named-agents-run). The routine authoring tools act as the
person alone, so do not offer them to a named agent yet. A [routine](routines.md#a-routine-as-a-named-agent)
may still run as one: you set its `actor`.

The [skill tools](skills.md#offering-stored-skills-to-the-agent) that write are not offered to it,
since a `SkillPolicy` is asked about the person alone. It lists and loads the person's skills.

A missing or anonymous `user` is refused: `act_as_named_agent` never lets an agent act on its own
grants for someone unknown. Work that no person asked for is a [standing duty](#its-charter),
which you queue.

### When it may not act

`act_as_named_agent` raises the kernel's `PrincipalUnavailable`, and no run starts, when:

- no agent has the handle, or it is disabled;
- it has no steward, the steward is deactivated, or `steward_valid` answers `False`;
- its identity names no one, or someone deactivated.

The refusal is terminal. Nothing falls back to the steward's rights or the person's. A
person or an agent deactivated during a run, as far as the loaded objects say, has their next
spec call refused.

### In a worker

[Work items](work-items.md) do this for you: they queue the chain, run the agent and bring its
report back. For a queue of your own, a principal is not serialized. Queue `deps.chain` and resolve it where the work runs, so that
an agent disabled or a steward who left in between stops it:

```python
from django_service_specs import resolve_acting_for

from django_spec_agents import AgentDeps
from django_spec_agents.named_agents.named_agent_principals import named_agent_principals

chain = tuple((kind, identifier) for kind, identifier in queued)  # JSON gave back lists
principal = resolve_acting_for(chain, principal_resolvers=named_agent_principals(NamedAgent))
deps = AgentDeps(user=principal.chain[-1], principal=principal, chain=chain)
```

For a thread that stores its chain, `act_as_stored_chain` does this and checks who asks: see
[Every run of the thread](work-items.md#every-run-of-the-thread).

These deps carry no charter, so neither the agent's [instructions](#its-instructions) nor its
[amounts](#its-charter) reach the run. `act_as_named_agent` and `act_as_stored_chain` set one.

The three go together: `AgentDeps` raises `ValueError` for a `chain` with no `principal`, and
for an `ActingFor` with no `chain`.

## Its charter

A named agent may also have work of its own, which no person asked for: a **standing duty**.
Nobody's permissions narrow it then, so its **charter** does. Queue one as a
[work item](work-items.md#a-standing-duty) with an empty chain:

```python
agent.charter_tools = ["list_invoices", "flag_invoice"]
agent.charter_run_usd = Decimal("0.50")
agent.charter_day_usd = Decimal("5")
agent.save()

enqueue_work(WorkItem, "triage", "Flag the invoices that are overdue.", [])
```

To run one on a schedule, use a [routine](routines.md#a-routine-as-a-named-agent) with an `actor`
and no `requester`. This section holds for both.

A duty needs the `[harness]` extra, and so does an amount: without it the run is refused with
`ImproperlyConfigured`.

| Field | Default | What it sets |
| --- | --- | --- |
| `charter_tools` | `[]` | the names of the tools a duty may call. **An empty charter permits nothing**: no duty is queued or run |
| `charter_run_usd` | `None` | the most it may spend in one run |
| `charter_day_usd` | `None` | the most it may spend in a UTC day |
| `charter_max_failures` | `3` | how many duties may fail in a row before it is disabled; `None` for no limit |

**The tool list is strict.** It covers every tool the run would offer, the ones a capability adds
included (memory, skills, delegation), and a provider's own tools by their kind, such as
`web_search`. A call to any other tool is not run, and the model is told so. A name in it grants
nothing: a spec still asks its permission checks, about the agent alone.

**A tool that needs an approval still does.** The run parks, and the steward answers it in the
duty's thread, which is theirs.

**The steward can still be reached through the request.** `AgentDeps.user` is `None` in the run,
but the thread belongs to the steward, so `deps.call_context["request"].user` is them, and a tool
that asks the request acts for them: `read_attachment` reads their files. Leave such a tool out of
the charter unless that is what you mean.

**Emptying a charter stops new work.** A run that continues a duty's thread, as after an approval,
still starts, and may call nothing.

**The two amounts hold in every run of the agent**, one for a person included, and people and
duties share the day's. They are counted in the store your model returns, and a run of an agent
with an amount and no store is refused:

```python
from django_spec_agents.contrib.store.default_spend_store import DefaultSpendStore


class NamedAgent(AbstractNamedAgent):
    ...

    @classmethod
    def spend_store(cls):
        return DefaultSpendStore()
```

As with [spend limits](policy.md#spend-limits), a model with no known price counts as nothing,
and the request that crosses the amount is still paid. If that was the run's last request, the
run ends well and the agent stays enabled. An agent run inside another's tool has a run amount of
its own; the day's is shared.

### What disables it

A duty has no one watching, so the package disables the agent, with the cause in `paused_reason`,
when:

- a duty reaches one of the two amounts;
- a duty loops. The checks are those of [loop detection](policy.md#a-run-that-loops) with
  `action="error"`: by default five equal calls, three equal calls with the same result, three
  A-B cycles, or a text repeated three times. Set `AgentConfig.loop_detection` on the mount to
  change a threshold, or turn one off with `None`, such as for a tool the duty polls;
- `charter_max_failures` duties in a row failed. One whose worker died counts once
  [you settle it](work-items.md#when-a-worker-dies); a routine's is not counted, and pauses the
  routine. A duty that ends well starts the count over;
  one that is cancelled or waits for an answer changes nothing.

For a limit or a loop, `paused_reason` says which. For any other error it has only the error's class,
such as `ValueError`: its text may hold what the reader may not see, and is in the worker's log.

A run stopped from outside, as by `asyncio.wait_for`, looks cancelled. Give your runner's timeout
to `agent.run(timeout=...)` for it to count as a failure.

In a run for a person an amount ends that run and the agent stays enabled, and only the mount's
own loop detection applies. A duty refused before its first request because the day's money was
already spent leaves the agent enabled too.

### When its steward is lost

An agent whose steward left is refused each time it would act. `disable_agents_without_steward(model)`
also disables it, so that a person sees it and hands it over:

```python
from django_spec_agents.named_agents.disable_agents_without_steward import (
    disable_agents_without_steward,
)

handles = disable_agents_without_steward(NamedAgent)
```

[`manage.py run_due_routines`](routines.md#firing-due-routines) does that for every named agent
model before it fires anything. Call it yourself when you run no routines.

**Only a valid steward enables an agent again.** `save()` and `full_clean()` raise
`ValidationError` when a disabled agent would be enabled and `steward_valid` does not hold for the
steward it then has. Enabling one clears `paused_reason` and `charter_failures`. A queryset
`update()` skips all of this, as it skips every `save()`.

**A save does not undo a pause it has not seen.** An instance you read while the agent was enabled
does not enable it again after the package disabled it, and keeps the row's `paused_reason`: read
the row again first. That holds for a pause that lands during the save too, because `save()` locks
the row until its transaction ends. Mind these:

- **An instance read after the pause does enable the agent**, if you set `enabled` on it. A form
  that a person opened before the pause and submits after it does that, since the instance is read
  on submit. Leave `enabled` out of a form that is for other fields.
- **`post_save` runs before the commit**, so queue a task from it with `transaction.on_commit`.
- **Inside your own `atomic()` block the lock lasts until that block ends**, and a duty that ends
  meanwhile waits to write how it did. If the block is rolled back, save the same instance again to
  enable the agent, or to write the reason.
- **After a rollback, do the same save again at once, or read the whole row again** with
  `refresh_from_db()` and no `fields`. The instance knows its save was rolled back only while
  `updated_at` is still what that save found. Any other save moves it, one of the same instance with
  `update_fields` too. Then an enable or a reason that was rolled back can be dropped with no error,
  and a disable that was rolled back reads as done, so after a later pause `enabled = True` enables
  the agent.
- **An instance read while the agent was disabled disables it again** if you save it in full after
  someone else enabled it.
- **SQLite has no row locks**, so there a save holds the whole database for writing.
- To change why a disabled agent is paused, read it, set `paused_reason` and save.

### In an agent you build yourself

`build_agent` and `child_lineage_for` add `CharterGuard`, the capability behind all of this. It also
sends the agent's [instructions](#its-instructions). Add it to an `Agent` you construct yourself:

```python
from django_spec_agents.policy.charter.charter_guard import CharterGuard

agent = Agent(model, capabilities=[CharterGuard()])
```

It reads `AgentDeps.charter`, which `act_as_named_agent` and `act_as_stored_chain` set. Pass it a
`LoopDetectionConfig` to change a duty's loop thresholds; one given to `agent.run()` instead is not
read. Three things stay yours:

- an output function you give the agent runs whatever the charter names;
- an agent that a tool runs needs a `CharterGuard` of its own, and with one it is sent the same
  instructions;
- an `Agent` without one is not bounded at all, and is not sent the instructions.

## What the audit records

Every tool call of a named agent's run is audited with the whole chain, in
[`AuditEvent.chain`](policy.md#what-lands-in-a-record): the agent first, then each link it
works for. An ordinary run's events carry `None` there.

## Its memory

`memory_namespace_for_run(deps)` is the owner to give a memory capability: the agent's own
(`agent-<handle>`) in a named agent's run, and `memory_namespace_for_user(deps.user)` in any
other. What an agent learns working for one person is therefore read when it works for the
next, so tell people that before they address one.

```python
Memory(DefaultMemoryStore(), namespace=lambda ctx: memory_namespace_for_run(ctx.deps))
```

**Adding named agents to a host that already has memory? Change its resolver.** The usual one,
`memory_namespace_for_user(ctx.deps.user)`, gives a named agent the person's own memory to read
and write, because `deps.user` stays the person. Nothing refuses it. Use
`memory_namespace_for_run(ctx.deps)`, which answers the same as before in every other run.

Give the store no request here. `DefaultMemoryStore(request)` keeps every row under the person
who asks, so the agent would have a separate memory for each person and a purge by its handle
would miss them all. A resolver that reads the request, `memory_namespace(request)`, is worse: it
gives the agent the person's own memory.

The memory belongs to the handle, not the row. A new agent given a deleted or renamed agent's
handle reads the old memory, and agents of two concrete models with one handle share it. When
you delete or rename an agent, clear `memory_namespace_for_agent(handle)` for the old handle:
with the reference store, `DefaultMemoryStore.purge(memory_namespace_for_agent(handle))`.

## Its connectors

Each connector says whose credential it connects with through
[`credential_holder()`](connectors.md#whose-credential): the person who asks, the agent, or
one for everyone.

## Coming from `sponsor`

Before 0.83.0 the steward was called the sponsor. No old name works any more, and until you rename
yours no agent acts. In one change:

1. **Rename the field on your model**, `sponsor` to `steward`, and `sponsor_valid` on your policy to
   `steward_valid`. Rename them wherever else your code says them, such as in `new_agent()`, the
   admin, a queryset or a fixture.
2. **Run `manage.py makemigrations` and answer `y`** when it asks whether the field was renamed.
   Django asks only when nothing else about the field changes, so leave its `related_name`,
   `verbose_name` and the like for a second migration. Read the migration: it must have a
   `RenameField`. If Django did not ask, or you ran it with `--noinput` or answered `N`, it removes
   the column and adds an empty one, and you lose who answers for every agent: delete it and make it
   again.
3. **Run `manage.py migrate`.**

With django-ag-ui, upgrade it to 0.152.0 in the same change: older versions query `sponsor`.

`RenameField` renames the column, so a process still on the old code fails on each query of the model
until it restarts, and so does one on the new code before the migration. To deploy with both running,
keep the column's name:

```python
steward = models.ForeignKey(
    settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, db_column="sponsor_id"
)
```

`db_column` is the one option you may add in the same step: Django still asks. The migration then has
an `AlterField` and a `RenameField`, and neither runs any SQL.

| Old name | New name |
| --- | --- |
| `sponsor`, `sponsor_id` on the model | `steward`, `steward_id` |
| `sponsor_valid(agent)` on the policy | `steward_valid(agent)` |
| the error code `needs_sponsor` | `needs_steward` |
| `disable_unsponsored_agents`, and its module | `disable_agents_without_steward` |
| `NamedAgentResolver.sponsor_id(handle)` | `steward_id(handle)` |

A `paused_reason`, or the reason kept on a work item, that was written before keeps the old word.
Nothing reads it but people.
