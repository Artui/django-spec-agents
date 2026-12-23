# Impersonated runs

Support staff sometimes need to see what a customer sees. In an **impersonated run** the spec
tools answer as the customer, the **subject**, while the conversation belongs to the member of
staff who asked, the **actor**.

This is not a [named agent](named-agents.md): there, a tool runs only where everyone in the chain
may run it. Here it runs with the subject's permissions alone, so the switch itself has to be
allowed, by your project and by each spec.

## Start one

Set `principal` to the kernel's `Impersonating`, and leave `user` the actor:

```python
from django_service_specs import Impersonating

from django_spec_agents import AgentDeps

deps = AgentDeps(user=request.user, principal=Impersonating(request.user, customer))
```

`AgentDeps` raises `ValueError` where `user` is anyone but the actor, and where the run also has a
`chain`. With a deps class of your own, `SpecToolset` refuses the first at the call. A transport
that resumes a run, after an approval for example, must build the same deps again: the thread does
not store whom it impersonated.

Then say who may do this. `SERVICE_SPECS_IMPERSONATION_POLICY` is the dotted path to a
function of yours:

```python
# settings.py
SERVICE_SPECS_IMPERSONATION_POLICY = "support.access.may_impersonate"


# support/access.py
def may_impersonate(actor, subject):
    people = User.objects.filter(is_active=True).in_bulk([actor.pk, subject.pk])
    if len(people) < 2:
        return False
    return people[actor.pk].has_perm("support.impersonate") and not people[subject.pk].is_staff
```

With no policy set, every impersonated call is refused. The policy is asked on **every call**
between two active accounts, and again when a tool with a condition is listed, so keep it cheap
and free of side effects.

**Load both people again, as above, for a change to take effect in the middle of a run.**
The policy is handed the run's own two objects, as they were loaded when it began. Django keeps
the permissions a user object has answered with, and `is_active` is whatever the object says, so
`actor.has_perm(...)` alone keeps answering yes until the run ends.

A spec that nobody should run for someone else opts out:

```python
ServiceSpec(service=change_password, permissions=[IsOwner()], allow_impersonation=False)
```

## What a tool sees

| Where | Who |
| --- | --- |
| a spec's `permissions`, conditions and its `user` argument | the subject |
| `request.user`, `request.auser()` and `view.request.user` inside a spec | the subject; your own request object is unchanged |
| a spec's `impersonator` argument | the actor, and `None` in any other run |
| `ctx.deps.user` in a function tool, the [routine](routines.md) tools included | the actor |
| `ctx.deps.user` in your own `call_seeds` or `is_tool_listed` on `SpecToolset` | the actor |

**Some things a spec can reach still name the actor**, so a spec that scopes its rows through one
of them answers with the actor's:

- a method or property of the view that reads `self.request`, `get_queryset()` included
- session data, and a user the request had already cached
- the `HttpRequest` a DRF request wraps
- a `request` or `view` that your `call_seeds` returns, and your own `call_context` entries

Scope such a spec on the `user` it is handed.

`impersonator` is a reserved name since django-service-specs 0.50.0: declare it to record who
really made a change. A function tool reads `ctx.deps`, so it does **not** act as the subject.

A refused call is a failed result the model can read, and the run goes on. That covers a policy
that says no, a spec that opts out, and an actor or a subject whose `is_active` is false on the
object the run holds. No seed, condition or service of yours runs as the subject before the policy
has agreed. See [what a refusal does](policy.md).

A `get_user=` of your own on `SpecToolset` must answer with `ctx.deps.principal` itself in such a
run. Any other answer, or an `Impersonating` the deps do not carry, raises
`ImproperlyConfigured`.

Through the MCP bridge a refused call ends the run, unless the server answers
[denials as results](integrations.md#error-semantics). While the policy refuses the pair, the bridge
offers no tool.

## What stays the actor's

- **The thread.** A conversation store reads the request it is handed, so hand it the actor's.
  Nothing appears in the subject's history.
- **Memory.** `memory_namespace_for_run` answers with the actor's.
- **Spend.** The run counts against the actor's budget.

## What such a run does not have

- **Connectors.** None is connected, a shared one included, and no credential is read. The model
  is told that their tools are unavailable, and why.
- **Named agents.** `delegate_to` is not offered, and a named agent refuses to act in the run.
- **Child sessions.** None starts. `run_headless`, `run_agent_spec` and `run_work_item` opt out too,
  so a run cannot be started as the subject through them.
- **Interactive views.** A tool served through the [MCP bridge](integrations.md) runs as the
  subject, as `SpecToolset`'s do, and its answer carries no MCP App view: the view's page would
  act as the actor.

## What the audit records

Every tool call of such a run is audited with the subject, in
[`AuditEvent.impersonated`](policy.md#what-lands-in-a-record), as a `(kind, identifier)` pair such
as `("user", "42")`. The identifier is the primary key, or the subject's own text where it has
none. `LoggingAuditLogger` writes `impersonated=user:42`. A call the policy or the spec refused is
recorded too, as a failure that names the subject. So is a function tool's call, though such a tool
acts as the actor, and a [widget](widgets.md)'s calls made with the same deps.

The event does not name the actor: as in any run, that is the run's `user`, for your sink to add.
`chain` stays `None`, since it means a named agent working for someone. In any other run
`impersonated` is `None`, so a sink that stores its own columns should add one for it, or an
impersonated call will still read like the actor's own.

[The `agent.run` record](policy.md#the-run-level-record) of a run that was cut off is written by
your transport, not here, and names the subject only if the transport sets `impersonated` on it.
