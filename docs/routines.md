# Routines

A routine is a stored prompt for one agent, a schedule, and whom it runs as: "every
weekday at 8, run /what-is-on and tell me what is overdue". It runs as a person, as a
[named agent](named-agents.md) working for one, or as a named agent on its own. The
package gives you the model's fields, a policy protocol, the schedule vocabulary, the next-firing computation,
and the functions that write a routine. You bring the concrete model, its tenant
relation, its migration and the policy. No concrete routine model ships in the package,
and no default policy.

This page covers the storage, the rules, the sweep that fires a routine on schedule and
the spec each firing runs. Showing a firing's thread is the transport's.

## The model

Subclass `AbstractRoutine` and add whatever scopes a routine in your project:

```python
from django.db import models

from django_spec_agents.routines import AbstractRoutine, RoutinePolicy


class Routine(AbstractRoutine):
    team = models.ForeignKey("teams.Team", on_delete=models.CASCADE)

    @classmethod
    def routine_policy(cls) -> RoutinePolicy["Routine"]:
        return OwnRoutinesPolicy()


class OwnRoutinesPolicy:
    def visible(self, request):
        return Routine.objects.filter(requester=request.user)

    def can_write(self, request, routine):
        return routine.requester_id == request.user.pk

    def can_run(self, chain, routine):
        person = routine.requester
        if person is None:
            return False
        return person.is_active and routine.team.members.filter(pk=person.pk).exists()

    def new_routine(self, request):
        return Routine(team=request.user.team)
```

| Field | Meaning |
| --- | --- |
| `name` | What the person calls it, at most 120 characters |
| `agent_id` | The agent the routine runs |
| `prompt` | The message each firing sends, at most 20,000 characters |
| `schedule` | The schedule, as the JSON `schedule_to_json` writes; read it with `get_schedule()` |
| `timezone` | The IANA zone the schedule's wall times are read in; `get_timezone()` loads it |
| `requester` | The user each firing runs for, whoever created the routine; `None` for a [standing duty](#a-routine-as-a-named-agent). Deleting the user deletes the routine |
| `actor` | The handle of the named agent each firing runs as; empty for none |
| `enabled`, `paused_reason` | Off means it does not fire; a pause by the system says why |
| `preapproved_tools` | The tools a firing may call without parking, each with its pinned flag |
| `next_fire_at` | The next firing, in UTC, indexed; `None` while the routine is disabled |
| `last_run_id` | The queue's run id for the last firing |
| `last_thread_id` | The thread the last firing ran into |
| `created_by`, `created_at`, `updated_at` | Who wrote it, and when |

## The policy

`RoutinePolicy` is four methods:

- `visible(request)` returns every routine the caller may see, disabled ones too.
- `can_write(request, routine)` decides whether the caller may save `routine`, a new
  unsaved one or an existing row.
- `can_run(chain, routine)` decides whether `routine` may fire now. A firing has no request,
  so it is asked with the principals it runs as: the named agent first and the requester last.
  A routine with no `actor` has the requester alone. A standing duty has no person in it, so do
  not look its principal up among your users by `pk`: the policy above refuses one.
  Raise [`RoutineFiringSkippedError`](#a-temporary-no) instead of returning `False` when the
  answer is only "not now".
- `new_routine(request)` returns the unsaved routine a create writes to, with its scope
  already set. `list_routines` also asks it, to learn the model, so it must not raise for a
  user who may only read.

It may also set one attribute, `decides_standing_duties`, which says
[who sees a standing duty](#who-sees-and-edits-a-standing-duty).

### A temporary no

`False` from `can_run` turns the routine off until a person turns it on again, which is right for
someone who left the team. For a spent budget or a maintenance window, raise
`RoutineFiringSkippedError` with the reason:

```python
from django_spec_agents.routines import RoutineFiringSkippedError


class BudgetedRoutinesPolicy(OwnRoutinesPolicy):
    def can_run(self, chain, routine):
        if not super().can_run(chain, routine):
            return False
        if routine.team.budget_left <= 0:
            raise RoutineFiringSkippedError("The team's budget for this month is spent.")
        return True
```

Decide the permanent no first, as here, so a routine that should be turned off is not kept on by a
skip. The routine stays enabled, and only this firing is dropped:

| Where `can_run` is asked | A skip |
| --- | --- |
| The sweep | Enqueues nothing, moves `next_fire_at` to the next firing, logs the reason and lists the routine in `SweepResult.skipped` |
| The worker, when the answer changed after the sweep enqueued the firing | Runs nothing. The queue's `state` is `finished`, so the next sweep asks again. A queue of your own must report `finished` here too. The error is a kernel `ServiceError` and also a Django `PermissionDenied`, so test for `ServiceError` first, or the next sweep pauses the routine. An `outcome` method written as in [Queuing a headless run](spec-tools/background-runs.md#queuing-a-headless-run) says `error`, and django-spec-tasks keeps the reason on the run, as `refusal_detail` |
| Your own code, such as a "run now" button, through `authorize_firing` | Raises, and `str()` of the error is the reason. It is a `RoutineFiringRefusedError`, so code that catches that already answers with it |

The reason can reach whoever asked for the firing, so write it for them. A skipped firing is not
made up later: the routine fires next at its next scheduled time.

## A routine as a named agent

A routine with an `actor` runs as that [named agent](named-agents.md). Return the model of your
agents, and set the two fields where you create the routine:

```python
class Routine(AbstractRoutine):
    ...

    @classmethod
    def named_agent_model(cls):
        return NamedAgent
```

| `actor` | `requester` | Each firing runs as |
| --- | --- | --- |
| empty | a user | that user |
| a handle | a user | the agent working for that user: a spec runs only where both may run it |
| a handle | `None` | the agent alone, a **standing duty**, within [its charter](named-agents.md#its-charter) |
| empty | `None` | no one: it never fires |

`create_routine` always makes the caller the requester. It keeps an `actor` that your policy's
`new_routine` set, and the authoring card then names the agent too. A standing duty is yours to
create, in your own code or your admin: no function here makes one.

A firing never drops a link. The sweep, and the worker again, look every link up, and refuse the
firing when:

- the agent does not exist, is disabled, or has no valid sponsor or identity;
- the requester may no longer act;
- the agent runs another configuration than the routine's `agent_id`;
- the agent's policy `can_delegate` refuses the requester, or a standing duty's charter is empty.

The routine is then paused with that reason. It does not run as the requester, nor as the
sponsor. A model with no `named_agent_model()` cannot fire a routine with an `actor`: the sweep
logs it and counts it as failed.

The thread of a standing duty belongs to the agent's sponsor, who answers its approvals. A routine
with an `actor` needs the `[specs]` extra, and a standing duty the `[harness]` extra too.

### Who sees and edits a standing duty

No person asked for it, so your policy says. Set `decides_standing_duties` once `visible` and
`can_write` answer for routines with no requester:

```python
from django.db.models import Q


class TeamRoutinesPolicy(OwnRoutinesPolicy):
    decides_standing_duties = True

    def visible(self, request):
        mine = Q(requester=request.user)
        return Routine.objects.filter(mine | Q(requester=None, team=request.user.team))

    def can_write(self, request, routine):
        if routine.requester_id is None:
            return routine.team.leads.filter(pk=request.user.pk).exists()
        return super().can_write(request, routine)

    def can_run(self, chain, routine):
        if routine.requester_id is None:
            return routine.team.is_active
        return super().can_run(chain, routine)
```

`can_run` has to admit a standing duty too, or the sweep pauses it. The agent, its sponsor and its
charter were checked before it is asked, so it answers only for your project: here, a team that is
still active.

**A policy without it leaves each standing duty to its agent's sponsor alone**, while they are a
valid one. What `visible` and `can_write` answer about it does not count, so a policy that shows the whole
team, or that admits a routine with no requester, still shows and gives it to no one else.

`list_routines` and every write function apply this. In your own code ask
`may_write_routine(policy, request, routine)`, never `can_write` alone.

## The schedule

The vocabulary is closed, and there are no cron strings:

- `WeeklySchedule(weekdays, at)` fires on each weekday (0 is Monday, 6 is Sunday) at the
  wall time `at`, to the minute, in the routine's timezone.
- `IntervalSchedule(every_hours)` fires every N hours of elapsed time, whatever the
  timezone's clock changes do. An interval shorter than `MIN_ROUTINE_INTERVAL`, an hour,
  or longer than `MAX_ROUTINE_INTERVAL`, 366 days, is refused.

`parse_schedule(data)` reads a schedule from its JSON, `{"kind": "weekly", "weekdays":
[0, 1, 2, 3, 4], "at": "08:00"}` or `{"kind": "interval", "every_hours": 6}`, and
raises `InvalidRoutineError` for anything else. `schedule_to_json` writes it back.

`next_fire_at(schedule, timezone, after)` returns the first firing strictly after
`after`, in UTC. A weekly wall time a DST change skips fires shifted by the gap, so 02:30
on a spring-forward night fires at 03:30. A wall time it repeats fires once, at its first
occurrence. An interval adds its hours to `after`, so pass the firing just claimed rather
than the clock, or every late sweep pushes the cadence later.

## Writing

```python
from datetime import time

from django_spec_agents.routines import RoutineDraft, WeeklySchedule, create_routine

policy = Routine.routine_policy()
create_routine(
    policy,
    request,
    RoutineDraft(
        name="Overdue digest",
        agent_id="assistant",
        prompt="/what-is-on: tell me what is overdue",
        schedule=WeeklySchedule(weekdays=frozenset(range(5)), at=time(8, 0)),
        timezone="Europe/London",
        preapproved_tools=("archive_invoice",),
    ),
    guard=agent_guard,
    tool_defs=agent_tool_defs,
)
```

- `create_routine` makes the caller the requester and `created_by`, and refuses an
  anonymous caller with `RoutineWriteRefusedError`. It raises `InvalidRoutineError` once
  the caller holds `MAX_ROUTINES_PER_USER` (25) routines, counted on the model by
  requester, disabled ones included. The count is read before the insert, so two creates
  racing at the cap can both pass it; a host that needs a hard cap holds a lock around
  the call.
- `update_routine` replaces the fields but never the requester or the actor, whoever edits.
  `next_fire_at` moves only when the schedule, the timezone or `enabled` changes, so an
  edit to the prompt keeps an interval's cadence. An enabled routine carries no
  `paused_reason`, so turning one back on clears it.
- Both ask `may_write_routine`, and raise `RoutineWriteRefusedError` when the policy refuses.
  An update asks twice, once about the row as stored and once about the result, and a
  refusal leaves the instance it was given as it was. A blank name, agent or prompt, an
  oversized one, and a timezone `zoneinfo` cannot load raise `InvalidRoutineError`.

### Wording a refusal yourself

`InvalidRoutineError` says in English what is wrong, and says it again as data, so a form can
mark the field and show its own words. `field` names the `RoutineDraft` field at fault, or is
`None` for a rule about no single field. `code` is one of `ROUTINE_REFUSAL_CODES`, and `params`
holds the JSON values its text needs.

| `code` | `field` | `params` | The rule |
| --- | --- | --- | --- |
| `name_required` | `name` | `limit` | The name is blank. |
| `name_too_long` | `name` | `limit` | The name is over `limit` characters. |
| `agent_required` | `agent_id` | `limit` | The agent id is blank. |
| `agent_too_long` | `agent_id` | `limit` | The agent id is over `limit` characters. |
| `prompt_required` | `prompt` | `limit` | The prompt is blank. |
| `prompt_too_long` | `prompt` | `limit` | The prompt is over `limit` characters. |
| `timezone_unknown` | `timezone` | `timezone` | `zoneinfo` cannot load the timezone. |
| `schedule_malformed` | `schedule` | none | It is neither of the two schedules `parse_schedule` reads. |
| `weekdays_malformed` | `schedule` | none | The weekdays are not a list of integers, or one repeats. |
| `weekday_required` | `schedule` | none | A weekly schedule names no weekday. |
| `weekday_out_of_range` | `schedule` | none | A weekday is not from 0 (Monday) to 6 (Sunday). |
| `time_malformed` | `schedule` | none | The time is not an `HH:MM` string. |
| `time_not_local_minute` | `schedule` | none | A `WeeklySchedule` got a time with seconds or a timezone. |
| `interval_out_of_range` | `schedule` | `min_hours`, `max_hours` | The interval is not whole hours between the two. |
| `tool_unknown` | `preapproved_tools` | `tools` | The agent offers no tool with these names. |
| `tool_not_grantable` | `preapproved_tools` | `tools` | These are a connector's tools, which only a person approves. |
| `too_many_routines` | `None` | `limit` | The caller already holds `limit` routines. |

A later release may add a code, so fall back to `str(error)` for one you do not know. Your own
code can raise the error with a `field`, a `code` and `params` of its own, or with none of them.

## Letting the agent write routines

`authoring_toolset(policy, request, *, agent_id, guard)` gives a conversation's agent four
tools over the caller's own routines. Build it per request, with the mount's agent id and
the `ToolGuard` the agent runs with, and pass it in the run's toolsets:

```python
from django_spec_agents.routines import authoring_toolset

toolset = authoring_toolset(
    Routine.routine_policy(), request, agent_id="assistant", guard=agent_guard
)
```

- `list_routines` lists the routines the policy shows the caller whose requester is the
  caller, disabled ones too: a teammate's routine the policy happens to show is left out.
  The standing duties [they may see](#who-sees-and-edits-a-standing-duty) follow. It asks nobody.
- `create_routine`, `update_routine` and `pause_routine` always ask the user first. The
  tool raises `ApprovalRequired` itself and is marked with `SELF_GATED_METADATA_KEY`, so
  the guard never flips it: its `exempt` cannot waive the card, nor can `require_approval`
  swap it for a generic one. All three are in `NEVER_AUTO_APPROVED`, so `GrantedApprovals`
  and `ReviewedApprovals` leave them to the person; a project's own
  `HandleDeferredToolCalls` answers whatever it is given, so it must skip these names too.
  An approval that edits the arguments writes nothing and tells the model to call again,
  so the edited routine gets a card of its own. The call's deferred metadata carries an `x-confirm`
  card naming whom the routine runs as, the agent, the prompt, the schedule and timezone, whether the
  routine is enabled, and every pre-approved tool, a destructive one marked
  `(destructive, runs unasked)`. A change to the grant is an update, so it gets the card. A host
  [words the card itself](#wording-the-card) with `card_text=`.
- The model never names whom a routine runs as, nor its agent. A created routine runs for the
  caller on `agent_id`; an update or a pause reaches a routine by id only among those
  `list_routines` lists, and an update only one on `agent_id`, since its grant is pinned against this
  agent's tools. Every write still goes through `may_write_routine`, and a refusal comes back to
  the model as text, before any card when it can be known then.
- Each granted name is pinned through `guard` against the tools this run offers, leaving
  out client tools and these four, since a firing has neither. A broken draft, an unknown
  name or a schedule outside the vocabulary is sent back to the model as a retry, before
  the user sees a card.

To react to a write, pass `on_write=`: it is called with the saved routine after each
approved create, update and pause, in the thread and transaction of the write, so a
`transaction.on_commit` it registers runs once the write commits. A card waiting for the user,
an approval with edited arguments, a refusal and a routine on another agent call nothing. The row is saved before it runs, so an exception it raises fails the tool call
but keeps the write: keep it cheap, and catch inside it what may fail.

Compose it into browser runs only. A routine's firing hides all four
(`ROUTINE_AUTHORING_TOOLS`), whatever its mount offers, and a headless run has nobody to
answer the card.

The tools' schemas name the weekdays, so a tool-call card can show Monday where the model sent `0`.
The names are Django's own, in the language active when `authoring_toolset` is called. To put them
on a card, add the toolset to your catalog with
[`build_toolset_catalog`](tools.md#what-the-catalog-does-not-cover).

### Wording the card

The card is in English and names ids. To word it yourself, pass `card_text=`, a function that is
given a [`RoutineCard`](reference/routines.md#routinecard) and returns the card's text:

```python
from django_spec_agents.routines import RoutineCard, authoring_toolset


def card_text(card: RoutineCard) -> str:
    if card.operation == "pause":
        return card.default_text
    return f"{card.default_text}\nEach firing counts towards your team's quota."


toolset = authoring_toolset(
    Routine.routine_policy(),
    request,
    agent_id="assistant",
    guard=agent_guard,
    card_text=card_text,
)
```

**The card is what the person consents to.** Nothing else tells them what they approve, and nothing
checks that your text is complete. `card.default_text` covers every row of this table, so adding to
it is always safe. Text that replaces it, a translation included, should still tell the person:

| What the card must tell | Where it is | On |
| --- | --- | --- |
| What is about to happen, and to which routine | `card.operation`; `card.draft.name` for a create, `card.routine.name` and `card.routine.pk` for the others | all three |
| Whom it runs as | `card.routine.requester`, and `card.routine.actor` when a [named agent](#a-routine-as-a-named-agent) runs it: name both. With no requester the agent runs on its own | all three |
| The agent it runs on | `card.draft.agent_id`; `card.routine.agent_id` for a pause | all three |
| What it will do | `card.draft.prompt`, whole | create, update |
| When | `card.draft.schedule` and `card.draft.timezone` | create, update |
| Every tool it may call unasked, and which of them are destructive | each `name` in `card.grant`, and its `destructive` flag | create, update |
| Whether it will fire at all | `card.draft.enabled` | create, update |

`card.draft` and `card.grant` are `None` for a pause. For an update, `card.routine` is the stored
routine, so it still has the old values, and `card.draft` has the new ones. The default names the
routine by its old name only: compare `card.routine.name` with `card.draft.name` to show a rename.

- The function is synchronous. It runs off the event loop, so it may query the database. An `async`
  function is refused.
- It is called once for each card, before the person is asked, and not again when they approve. It
  only words the card: the write is built again from the call's own arguments, so changing
  `card.routine` in memory changes nothing. Do not save it.
- When it raises, or returns an empty or blank string or anything but a `str`, the tool call fails
  with a `RuntimeError`. Nobody is asked and nothing is written; in an agent from `build_agent` the
  error is logged and the model is told that the call failed. The default is not shown in its
  place, so the mistake is not hidden. A `gettext_lazy` string is not a `str`: use `gettext`.
- To translate, activate the person's language inside the function, with
  `django.utils.translation.override`.

The text travels as `x-confirm`, as the default does, so whatever shows the card needs no change.

## Pre-approved tools

A routine's firings run with no one watching, so a gated tool call parks the thread
unless the routine pre-approved the tool. The grant is made when the routine is created
or edited, and that edit is where a person approves it.

The grant pins each tool's flag. `pin_preapproved_tools(guard, tool_defs, names)` asks
the agent's `ToolGuard.requires_approval` about each named definition and records the
answer as `destructive`. A name none of `tool_defs` carries raises
`InvalidRoutineError`, so a typo is never recorded as a grant, and so does a
[connector](connectors.md)'s tool, which only a person approves (no routine, reviewer or
other grant). `create_routine` and
`update_routine` pin through it, checking every granted name against the agent's tools
on each write. While the agent stays the same, an update keeps the flag already pinned
for a tool the routine held, so an unrelated edit never re-approves a tool declared
destructive since. Moving the routine to another agent pins every tool afresh against
that agent's guard. A tool dropped from the list is revoked, and pins afresh if named
again.

`preapproved_exempt(routine)` returns the names a firing's guard exempts: only the
tools that were gated when granted. A tool granted while ungated and declared
destructive later is not among them, so its call parks. Passed to
[`GrantedApprovals`](policy.md#answering-a-gated-call-in-the-run) with
`f"routine:{routine.pk}"`, the same names are approved in the run and each call's result
and audit record carry the routine as `answered_by`.

## Firing due routines

The package ships no schedule of its own. Your project runs the `run_due_routines`
management command every minute or so, from cron, a systemd timer or its task scheduler,
and each run fires the routines that have come due since the last. It needs
`django_spec_agents` in `INSTALLED_APPS`.

First it disables each [named agent](named-agents.md#when-its-sponsor-is-lost) whose sponsor is
lost, of every named agent model installed.

The command sweeps every installed routine model whose `routine_sweep()` returns a
`RoutineSweep`; a model that keeps the default `None` is left alone:

```python
from django_spec_agents.routines import AbstractRoutine, RoutineSweep


class Routine(AbstractRoutine):
    ...

    @classmethod
    def routine_sweep(cls) -> RoutineSweep:
        return RoutineSweep(queue=firing_queue, spec_name="run_routine")
```

- `queue` is your [`FiringQueue`](reference/persistence.md#firingqueue), the same seam a queued headless
  run goes through, filled from django-spec-tasks or another task queue. Give it the optional
  [`outcome`](reference/persistence.md#outcomefiringqueue) method, as in
  [Queuing a headless run](spec-tools/background-runs.md#queuing-a-headless-run), and a routines
  list can tell a firing that failed, was cancelled, timed out or waits for an answer from one
  that completed. A queue without it works as before.
- `spec_name` is the name your queue's registry holds the firing spec under. The sweep
  enqueues it as the routine's requester, or as the sponsor for a standing duty, with
  `{"routine_id": <pk>, "thread_id": <id>}`,
  a fresh thread id per firing, which the spec runs into.
- `grace` is how late a missed firing may still run. Leave it `None` for one schedule
  period, measured from the firing that was missed: a day for a daily routine, three days
  for a weekday routine's Friday firing.

`due_routines(model, sweep, now=None, limit=100)` is what the command calls, for a project
that would rather call it from its own task. It claims the due rows in one query on the
indexed `next_fire_at`, with `select_for_update(skip_locked=True)`, and moves each to its
next firing in the transaction that enqueues it. Two sweeps that overlap therefore fire a
routine once: the second passes over the rows the first holds. Run it on a database that
honours `skip_locked`, such as PostgreSQL; SQLite ignores the lock.

For each claimed routine, in this order:

| The routine | The sweep |
| --- | --- |
| Its last firing `lapsed`: the worker died, or whom it runs as or the spec went away | Pauses it: `enabled` off, `next_fire_at` and `last_run_id` cleared, `paused_reason` naming the run |
| It is later than its grace, say after downtime | Skips it, logs it, and counts it as missed |
| Its last firing is still `pending`, or its thread still waits (below) | Skips it |
| The policy's `can_run` raises [`RoutineFiringSkippedError`](#a-temporary-no) | Skips it, logs the reason, and counts it as skipped |
| A link of its chain [may not act](#a-routine-as-a-named-agent), or the policy's `can_run` refuses it | Pauses it with that reason |
| Otherwise | Enqueues the firing with a fresh thread id, and stores the run id as `last_run_id` and the thread as `last_thread_id` |

However late the sweep, `next_fire_at` moves to the first firing after now, stepped from
the one claimed, so an outage fires a missed routine at most once and an interval keeps
its cadence. A routine whose handling raises is rolled back, logged and left for the next
sweep, and the others go on. The command prints one line per model, and `due_routines`
returns the same counts as a `SweepResult` of primary keys.

### A firing parked on a person

A firing that reaches a gated tool it was not granted parks its thread until someone
answers the approval card. Starting the next firing beside it would leave two threads
waiting on the same question, so the sweep asks the model first:

```python
from asgiref.sync import async_to_sync
from django.http import HttpRequest

from django_spec_agents import ThreadRunStatus
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore


class Routine(AbstractRoutine):
    ...

    @classmethod
    def thread_waits(cls, thread_id, principal) -> bool:
        request = HttpRequest()
        request.user = principal
        state = async_to_sync(DefaultRunStore().get)(thread_id, request=request)
        return state is not None and state.status == ThreadRunStatus.WAITING
```

`thread_waits(thread_id, principal)` is asked about `last_thread_id`, as the thread's
owner, and a `True` skips this firing. The hook is synchronous and the run store is
async and scoped by the owner a request carries, so it builds a request for that user
and bridges the call. The owner is the requester, or a standing duty's sponsor
(`routine.thread_owner()`). The default returns `False`, so a project that
does not fill it fires on schedule whatever its last thread is doing.

## The firing spec

The sweep enqueues the firing; `run_agent_spec` is the kernel spec your queue's worker runs
it with. It needs the `[specs]` extra, so import it from its module:

```python
from django_spec_agents.routines.run_agent_spec import run_agent_spec

registry.register("run_routine", run_agent_spec(Routine, headless_runner, timeout=600.0))
```

Register it under the `spec_name` your `RoutineSweep` names. `headless_runner` is the
transport's [`HeadlessRunner`](reference/persistence.md#headlessrunner), and `timeout` is
required: every firing's run has a deadline, in seconds.

The worker runs it as the user the sweep enqueued it as, with the sweep's `{"routine_id",
"thread_id"}`. Its permission check refuses a routine that does not exist, one
`authorize_firing(policy, routine)` refuses, which asks your policy's `can_run`, and a caller who
is not the routine's `thread_owner()`. The queue asks
it at enqueue and the worker again before the run, so a routine your policy stops allowing in
between lapses the firing, and the next sweep pauses the routine. A
[temporary no](#a-temporary-no) ends the firing without pausing it.

It runs the routine's prompt on its agent, into the sweep's thread, one thread per firing,
passing the runner `routine_id=str(routine.pk)`, which the runner saves on the thread's
conversation (`Conversation.routine_id`), so every firing's thread names its routine and
not only the newest. It returns at the run's first stop, presenting `{thread_id, run_id, outcome, waiting}`:

| `outcome` | What happened |
| --- | --- |
| `completed` | The run ended with an answer |
| `waiting` | A gated call the routine did not pre-approve parked the thread; `waiting` lists each call it parked on |
| `timed_out` | The run passed `timeout`; what it produced is kept |
| `error` | The run failed, a tool call refused about a row included |

A routine with an `actor` runs as its chain. The runner is given the chain in `lineage`, saves it
on the thread, and passes the thread to
[`act_as_stored_chain`](child-sessions.md#in-a-named-agents-run) before this run and every later
one, as for a [work item](work-items.md). A runner that does not is refused, and the firing fails:
it never runs as the person alone.

Each is a firing that ran, so the task ends `SUCCEEDED` whatever the outcome. A parked
thread is resumed by a person on its approval card, never by the queue.

The run is composed with three things beside the mount's own:

- [`GrantedApprovals`](policy.md#answering-a-gated-call-in-the-run) over
  `preapproved_exempt(routine)`, marked `routine:<pk>`. A pre-approved tool that was gated
  when granted runs in the same run without parking, and its result carries
  `answered_by: "routine:<pk>"`. A tool granted ungated and declared destructive since is
  not among them, so its call parks. The approval is the only step it skips: the kernel's
  own authorization still runs, so a pre-approved spec tool that a link of the chain may not call is
  refused. A refusal of the caller reaches the model as a failed result and the run goes
  on; a refusal about a row ends it `error`
  ([which denials end the run](policy.md#a-denial-about-a-row-is-not-a-tool-failure)).
- The grant, recorded on the thread: the firing's first request carries, under
  `ROUTINE_GRANT_KEY` in its `metadata`, the routine's id, its last edit (`updated_at`), the
  `answered_by` mark and the pre-approved tools as granted, each with its pinned flag.
- No routine-authoring tools: none of `ROUTINE_AUTHORING_TOOLS` (`create_routine`,
  `update_routine`, `pause_routine`, `list_routines`) is offered to a firing, whatever the
  agent's mount offers.

The spec declares `atomic=False`, so no transaction spans the run, and `idempotent=False`:
a worker that dies mid-run is not run again, its firing reads `lapsed`, and the sweep
pauses the routine.

## Upgrading from 0.59

`principal` became `requester`, which may be empty, and `actor` is new. Your project owns the
migration, and **`makemigrations` writes the wrong one**: it does not ask whether you renamed the
field, and removes `principal` with whom every routine runs as. Write this one by hand, with
your app's label, the model's name and your last migration:

<!-- fmt:off -->
```python
--8<-- "tests/routines/migrated/migrations/0002_routine_requester_and_actor.py"
```
<!-- fmt:on -->

If your model has a constraint or an index that names `principal`, Django does not rename it
there. Put `RemoveConstraint` or `RemoveIndex` before the `RenameField`, and add each one back on
`requester` at the end. Without that the migration fails on SQLite, and on PostgreSQL
`makemigrations` wants to rebuild them afterwards.

Each `principal` is kept as the `requester`, since the column is renamed in place, and every
`actor` starts empty, so each routine fires as it did. `makemigrations --check` then finds nothing
to do, unless your `Meta.ordering` names `principal`: change it to `requester`, and let
`makemigrations` record that. Code from before the upgrade cannot read the new column, so stop `run_due_routines` while
you deploy.

Then change your policy:

- `can_run(principal, routine)` is `can_run(chain, routine)`. With no `actor`, `chain[0]` is the
  user you were given before.
- Read `requester` where you read `principal`, in `visible` and `can_write` too.
- Set `decides_standing_duties` only when you want someone other than the sponsor to see standing
  duties.

django-ag-ui reads the new fields from 0.118.0.

## Finding the model, and refusing one with no policy at startup

There is no setting naming the routine model: the core reads no Django settings. Your
code holds the model and its policy, and passes the policy to every function above and
to whatever transport serves routines, as a constructor argument.

Add the package's opt-in app to `INSTALLED_APPS`, as for
[user skills](skills.md#refusing-a-model-with-no-policy-at-startup). Its system check
walks Django's app registry: every installed concrete model that subclasses
`AbstractRoutine` must bring a policy, so `manage.py check`, `runserver` and `migrate`
fail otherwise:

| Id | When |
| --- | --- |
| `django_spec_agents.E002` | An installed `AbstractRoutine` subclass's `routine_policy()` returns `None`, which is `AbstractRoutine`'s default |

An abstract layer between `AbstractRoutine` and your model is not checked, because it
has no table. Import `django_spec_agents.routines` once the app registry is ready,
because it defines an abstract model.
