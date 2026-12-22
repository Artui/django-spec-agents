# Named agents

An ordinary run acts as the person in front of it: its tools run with that person's
permissions, and its memory is theirs. A **named agent** is a persistent participant with an
identity of its own. It has a handle, a configuration it runs, a principal it acts as, a
memory, and a **sponsor**, the person who answers for it.

It never gains anything from the person it works for, nor they from it: a spec runs only
where **both** may run it. The package ships no user interface and assumes no user model.

## Declare one

Subclass `AbstractNamedAgent`, add the `sponsor` foreign key, and return the policy and the
identities:

```python
from django.conf import settings
from django.db import models

from django_spec_agents.named_agents import AbstractNamedAgent


class NamedAgent(AbstractNamedAgent):
    sponsor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)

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
| `agent_id` | the configuration it runs, one of yours; many named agents may share it |
| `identity_key` | what your identity resolver looks its principal up by |
| `enabled`, `paused_reason` | whether it may act, and why not |

The handle keys the agent's memory, which outlives it: see [Its memory](#its-memory).

With `django_spec_agents` in `INSTALLED_APPS`, `manage.py check` refuses a concrete model
that brings no policy (`django_spec_agents.E005`), no identity resolver (`E006`) or no
`sponsor` (`E007`).

### The policy

`NamedAgentPolicy` has five methods and no defaults, because each is a decision about your
own access rules:

| Method | Answers |
| --- | --- |
| `visible(request)` | which agents the caller sees |
| `can_mention(request, agent)` | whether they may have it work for them |
| `can_delegate(chain, agent)` | whether those acting, the actor first, may hand it work |
| `can_write(request, agent)` | whether they may create, edit, disable or delete it |
| `sponsor_valid(agent)` | whether its sponsor may still answer for it |

The package asks `sponsor_valid` itself, each time an agent is resolved, and `can_delegate` when
work is queued for an agent and again when a worker takes it. The other three are yours to ask in
the views you build, before you call anything below.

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
`INSTALLED_APPS`, migrate, create a user and an `AgentUser(user=..., identity_key=...)` for
each agent, and return `AgentUserResolver()`. The app gives the user no permission and no
password: what the agent may do is what you grant that user.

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

`MCPToolset` cannot run as a principal, because django-spec-mcp calls as a user with a primary
key. In a run with a `principal` it offers no tool and refuses every call, so serve those
specs with [`SpecToolset`](integrations.md#specs-specs-as-tools).

A child session it starts is another named agent's, with that agent in front of the chain: see
[Child sessions](child-sessions.md#in-a-named-agents-run). The routine authoring tools act as the
person alone, so do not offer them to a named agent yet.

An agent that works for no one, a missing or anonymous `user`, is refused: it does not act on
its own grants for someone unknown.

### When it may not act

`act_as_named_agent` raises the kernel's `PrincipalUnavailable`, and no run starts, when:

- no agent has the handle, or it is disabled;
- it has no sponsor, the sponsor is deactivated, or `sponsor_valid` answers `False`;
- its identity names no one, or someone deactivated.

The refusal is terminal. Nothing falls back to the sponsor's rights or the person's. A
person or an agent deactivated during a run, as far as the loaded objects say, has their next
spec call refused.

### In a worker

[Work items](work-items.md) do this for you: they queue the chain, run the agent and bring its
report back. For a queue of your own, a principal is not serialized. Queue `deps.chain` and resolve it where the work runs, so that
an agent disabled or a sponsor who left in between stops it:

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

The three go together: `AgentDeps` raises `ValueError` for a `chain` with no `principal`, and
for an `ActingFor` with no `chain`.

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
