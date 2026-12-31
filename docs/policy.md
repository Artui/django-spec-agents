# Policy

Two orthogonal concerns ride the Pydantic-AI capability seam: an **audit trail**
over every tool call, and an **approval gate** for destructive ones. Both are
off by default.

## Audit

Set an `audit_logger` on the config and `build_agent` composes an
`AuditCapability`:

```python
from django_spec_agents import AgentConfig, LoggingAuditLogger, build_agent

agent = build_agent(registry, AgentConfig(model=..., audit_logger=LoggingAuditLogger()))
```

It hooks pydantic-ai's tool execution itself, which is the point: it times and
records **every tool the agent runs**, not just the ones in the registry —
MCP and spec-toolset bridges, attachment tools, everything. A per-tool
wrapper would miss the composed toolsets.

`NullAuditLogger` is the no-op default; `build_agent` skips composition entirely
when the logger is null, so "auditing off" costs nothing.

### What lands in a record

`AuditEvent` carries `tool_name`, `arguments_repr`, `duration_ms`, `success`,
and optional `error` / `result_size`.

A [named agent](named-agents.md)'s call also carries `chain`, everyone it acts for as
`(kind, identifier)` pairs, the agent first: `(("agent", "triage"), ("user", "7"))`.
`LoggingAuditLogger` writes it as `chain=agent:triage,user:7`. It is `None` for a run with no
named agent. A sink that records who acted should store it, because the run's user is then only
the person the agent worked for.

An [impersonated run](impersonation.md#what-the-audit-records)'s call carries `impersonated`, the
person the run is logged in as: `("user", "42")`, or `impersonated=user:42` on the log line.

`user_id` is the primary key of the run's `deps.user` as text, `user=7` on the log line. In an
impersonated run it is the actor, and `impersonated` is the subject. It is `None` for an anonymous
user, and `<unprintable>` when reading the user raised, which never fails the call.

`clearance` says what let the call run, as `clearance=` on the log line. Read it with
[`answered_by`](#answering-a-gated-call-in-the-run):

| `clearance` | `answered_by` | What happened |
| --- | --- | --- |
| `approved` | `None` | A person approved this call |
| `approved` | `routine:7`, `reviewer:...`, `host` | It was approved in the person's place, by what is named |
| `always_allowed` | `None` | A [connector](connectors.md)'s tool ran unasked, since the person always allows it |
| `not_needed` | `None` | The tool asks nobody |

To count what people approved, test both fields: `approved` alone includes grants and the reviewer.
An answerer of your own that does not set `ANSWERED_BY_KEY` is recorded as a person. `clearance` is
`None` on a record that is no tool call, such as `agent.run` or `widget.compile`, and on a widget's
call that was refused before anything let it run. On a refused call, `clearance` says how the call
was presented, not that it ran: a connector call [refused right before it
runs](connectors.md#what-is-checked-again-before-each-call) can read `always_allowed` after the
always-allow was taken back.

**There is one record per tool execution, and it describes the tool's own
execution**, whatever other capabilities sort ahead of audit, which is
every capability that is not innermost, and on every supported pydantic-ai release:

- `arguments_repr` holds the arguments the tool received, after every other
  capability's `before_tool_execute` has rewritten them.
- `success` and `error` describe what the tool did. `error` reads
  `Type: message` for the exception the tool raised, before anything converts
  it or recovers from it.
- `result_size` is the length of the tool's own result, before any
  `after_tool_execute` rewrites it.
- `duration_ms` spans the tool alone: from after every other capability's
  `before_tool_execute` to before any `on_tool_execute_error` or
  `after_tool_execute`. Time spent in other capabilities' hooks is not in it.

A capability that **sorts after audit**, as another innermost one may, is outside that promise. It runs between audit and the tool, so
what it does can reach the record, on every pydantic-ai release and through
any of its hooks, and the record is then not the tool's own.
[A capability that sorts after audit](#a-capability-that-sorts-after-audit)
says when a capability sorts there and gives measured examples of what it
changes.

**A failure is recorded as the failure, whatever a capability ahead of audit
does with it next.** The
[failure policy](#what-a-raising-tool-costs) turns a tool's exception into a
`ToolFailed` for the model, redacted unless `include_detail` is set; the record
still names the exception the tool raised, because this is the operator's copy.
A capability whose `on_tool_execute_error` returns a value in the exception's
place has decided what the run does next, not what the tool did, so that
failure is recorded as a failure too. One that
[sorts after audit](#a-capability-that-sorts-after-audit) is the exception:
a recovery in its error hook is recorded as a success, and so is one in its
wrapper when the tool raised `ModelRetry` or `ToolFailed`.

On an ordinary call two exceptions never reach any capability's error hook,
and are recorded as they propagate. A `ToolFailed` that **a tool raises
itself** is converted by pydantic-ai into a `ToolFailedError` carrying the same
message, so `raise ToolFailed("model copy") from e` is recorded as
`ToolFailedError: model copy`, and the policy is never handed it. The MCP
bridge's refusals arrive the same way. A `ModelRetry` is recorded as
`ToolRetryError: <message>`, and the retried call gets a record of its own.
From a code-mode sandbox, whose nested tool manager converts neither, both are
recorded as raised: `ToolFailed: model copy` and `ModelRetry: <message>`.

**Once a tool's retry budget is spent, its `ModelRetry` is recorded
differently.** On an ordinary call pydantic-ai raises another exception in its
place, from inside the call, so it does reach the error hooks, and the [failure
policy](#what-a-raising-tool-costs) converts it into a failed result like any
other. The record names that exception's class, which depends on the version:

| pydantic-ai | The record's `error` |
| --- | --- |
| 2.69 to 2.81 | `UnexpectedModelBehavior: Tool '<name>' exceeded max retries count of <n>...` |
| 2.82 and later | `ToolRetriesExceeded: Tool '<name>' exceeded max retries count of <n>...` |

`ToolRetriesExceeded` subclasses `UnexpectedModelBehavior`, so code that catches the
base class, or names it in `reraise`, works on both. A query or an alert that
matches the record's text has to accept both names.

**A `ToolFailed` keeps its own message, cause or not**, because whoever raised
it chose that message as the outcome: a tool, or a toolset such as the spec
bridge. Its cause can say less than the message does: a spec tool's timeout
names the limit in the message, while the `asyncio` timeout it is raised from
has no text at all. Neither an exception's cause nor its context is read into
the record. A tool's own `ToolFailed` is recorded as
`"ToolFailedError: <message>"`, or as `"ToolFailed: <message>"` when it is
called from a code-mode sandbox, where a subclass is recorded under its own
name, as a connector's `ConnectorLimitError` is.

**A call that never runs the tool produces no record.** Two things mark one:

- **It stopped before audit's `before_tool_execute`**, with any exception: a
  veto, a `ModelRetry` asking for different arguments, or an error.
- **Its outcome is one pydantic-ai treats as not executed**: a
  `SkipToolExecution` veto, or a `CallDeferred` or `ApprovalRequired`
  deferral, wherever it was raised. A tool can raise either deferral itself,
  and a toolset can raise one for it, as pydantic-ai's
  `FunctionToolset.approval_required()` does.

So neither a call pydantic-ai-harness's guardrails or tool-call judge veto, nor
a destructive call the [gate](#the-destructive-tool-gate) holds for approval,
nor any other call deferred for approval has a record. The approved call is
recorded when it is resumed and runs, like any other. A call deferred to
external execution never runs in this process, so it has no record here: the
record belongs to whatever executes it, as a record of what was refused
belongs to whatever refused it.

Audit never changes what the run sees. Its error hook re-raises what it is
handed, and a sink that raises is caught and logged to the
`django_pydantic_agent.audit` logger, costing the record rather than the run.
For a [connector's](connectors.md#what-is-written-about-a-failure) tool that line has
the sink error's class names and where it was raised, with no message or traceback.

Arguments are stored **as a string** (typically JSON-encoded), deliberately: it
keeps records cheap to serialize and discourages retaining raw sensitive values. They are not
redacted. A logger of your own can do that:

```python
from dataclasses import replace

from django_spec_agents import AuditEvent, LoggingAuditLogger


class RedactingAuditLogger(LoggingAuditLogger):
    def record(self, event: AuditEvent) -> None:
        super().record(replace(event, arguments_repr="[redacted]"))
```

`error` is the tool's own message, and it can quote an argument too. `LoggingAuditLogger` prints it
whole, except for a [connector's](connectors.md#what-is-written-about-a-failure) call: there it
prints the error's class names only, since the message can quote a URL that holds a key. The record
your own logger is given keeps the message.

`organization_id` and `target_type` exist on the shape but are `None` at this
layer — tool arguments are domain-opaque here. A custom `AuditLogger` fills them
from its own tenancy, looked up by `user_id`, and its domain model.

### The run-level record

One record isn't a tool call: when a client disconnects mid-run, the transport
records `tool_name="agent.run"` with `success=False` and an `error` starting
`"cancelled:"`. That keeps cancelled runs distinguishable in an audit sink
without widening the `AuditLogger` protocol to carry a second event shape.

Write your own sink by implementing `AuditLogger` — a database table, a
log-shipping pipeline, whatever your compliance story needs.

## The destructive-tool gate

Pydantic-AI supplies the *mechanism*: a tool whose definition is
`kind="unapproved"` defers to an interrupt the client approves or denies.
`ToolGuard` supplies the *policy* — at `prepare_tools` time it flips a plain
`function` tool to `unapproved` when the tool is destructive, so **server-side**
tools get the same confirmation gate a web component already applies to
client-registered ones.

```python
from django_spec_agents import AgentConfig, ToolGuardConfig

config = AgentConfig(
    model=...,
    tool_guard=ToolGuardConfig(
        enabled=True,
        exempt=frozenset({"send_receipt"}),
        require_approval=frozenset({"export_report"}),
    ),
)
```

**Off by default.** `ToolGuardConfig.enabled` is `False`, so the gate never
surprises a project that hasn't opted in.

### How a tool is judged destructive

When enabled, a tool is gated unless its name is in `exempt`, and it is gated
when **either** it is destructive **or** its name is in `require_approval`.
`exempt` wins over `require_approval`.

A tool marked with `SELF_GATED_METADATA_KEY` asks for approval from its own body, with a
card built from the call, as the [routine writes](routines.md#letting-the-agent-write-routines)
do. The guard never flips it, so naming it in `require_approval` cannot replace its card
with a generic one, and `exempt` cannot waive it; `requires_approval` answers `True` for it.

Destructiveness is unified from every vocabulary a toolset declares it in, so
one hook covers every tool regardless of origin:

- **Registry tools** — `@tool(destructive=True)`. The flag lives on the spec and
  never reaches pydantic-ai as a bare callable, so the guard reads it from the
  registry directly at construction.
- **MCP bridged tools** — the bridge maps each tool's annotations onto
  `DESTRUCTIVE_METADATA_KEY`, which the guard reads from pydantic-ai's tool
  metadata. A tool is marked unless its `readOnlyHint` is true or its
  `destructiveHint` is false, as MCP reads the pair; a tool listed with no
  `annotations` is not marked.
- **MCP tool annotations** — `metadata["annotations"]`, read by the bridge's own
  rule: annotations that say anything mark the tool destructive unless
  `readOnlyHint` is true or `destructiveHint` is false. A field that is `None` is
  unsaid, so the full dump a remote MCP client stores (every field present,
  the ones the server never sent `None`) reads as the plain dict does, and
  annotations that say nothing at all, `{}` or all `None`, mark nothing. It is how
  a toolset speaking MCP's own vocabulary says it mutates: a `ServiceSpec`
  exposed through `SpecToolset` writes `readOnlyHint: False`, and a remote
  server's tools arrive with its annotations. Without this the *same* spec would
  be gated over an MCP bridge and ungated attached in process, so a transport
  swap would remove the gate silently.
- **The `x-destructive` schema stamp** at the root of `parameters_json_schema`,
  which is what `build_input_schema` writes. A project deriving a schema with
  that helper and attaching the tool through `toolsets=` gets the gate from it.
- **`require_approval`** — an explicit opt-in for anything the rest miss.

A hint has to *say* something. Annotations that say nothing, an absent stamp, or
metadata of some other shape entirely leave the tool alone — silence is not a
claim, and `require_approval` is the answer for a tool whose source declares
nothing. Annotations that say anything are read by MCP's defaults, as the
bridge reads them.

`DESTRUCTIVE_METADATA_KEY` still rides tool *metadata* rather than only the
schema, because metadata is the channel a bridge controls and the schema is the
tool author's; the guard reads both, and a client reads the schema alone.

### What is gated, and what is not

Worth stating plainly, because a system prompt that promises a confirmation the
server does not perform is worse than no promise at all:

- With **no `tool_guard`** — the stock configuration — every server-side tool
  runs the moment the model calls it. There is no interrupt and no card.
- With `tool_guard` **enabled**, a tool is gated when the registry, its
  metadata, its schema or `require_approval` says so, and not otherwise.
- The browser's own confirmation card is a **separate** path: it reads a
  *client-registered* tool's `parameters`, so it never sees a tool that executes
  server-side. Neither path substitutes for the other.

!!! warning "A spec's confirmation is not an approval gate"
    The only human gate on a server-side tool is `ToolGuard`. Three ways a
    deployment ends up without the gate it assumes:

    - **It is off by default.** A deployment that never sets
      `ToolGuardConfig(enabled=True)` has no approval gate on any tool.
    - **`exempt` wins over `require_approval`.** A name in both is never gated,
      and exempting a tool removes the human from its calls altogether.
    - **A confirmation written into a spec is not a substitute.** A spec that
      asks for confirmation by raising `AdditionalInputRequired` reaches the agent
      as an `input_required` result, because neither bridge can ask the caller
      mid-call; both turn it into a `ModelRetry` that tells the *model* to call
      the tool again with the missing argument (a `confirmed` flag, say). The
      model can supply that itself on the next turn. On a page that confirmation
      is a prompt for a person; on the agent route it is a retry, not a security
      boundary. An operation that needs a human decision belongs in
      `require_approval`. A bridged mutation is gated by
      default while the guard is enabled, but only until its name is in `exempt`
      or a registration overrides the annotation with `readOnlyHint: True` or
      `destructiveHint: False`.

## Answering a gated call in the run

A gated call ends the run and waits for a person, unless an in-run answerer approves it
first. Two answerers ship, both on pydantic-ai's `handle_deferred_tool_calls`; the guard
still gates the call, and the answerer only answers it:

- **`GrantedApprovals(names, answered_by)`** approves a fixed grant. A routine's firing
  spec can pass `GrantedApprovals(preapproved_exempt(routine), f"routine:{routine.pk}")`:
  only the tools that were gated when granted, so a tool declared destructive since parks.
- **`ReviewedApprovals`**, composed from `AgentConfig.approval_reviewer`, asks a second
  model, through pydantic-ai-harness's `ApprovalReviewer` (the `[harness]` extra), a
  yes/no risk question about each call. `no` approves the call, marked
  `reviewer:<model>`; `yes`, `unsure` and a failed review leave it for the person.

```python
from django_spec_agents import AgentConfig, ApprovalReviewerConfig, ToolGuardConfig

config = AgentConfig(
    model=...,
    tool_guard=ToolGuardConfig(enabled=True),
    approval_reviewer=ApprovalReviewerConfig(
        model="anthropic:claude-haiku-5-5",
        question="Could this destroy data, spend money, or leak secrets?",
        tools=["archive_order", "send_receipt"],
    ),
)
```

`tools` names the tools the reviewer answers for, or is `"all"`: every approval request,
including those a `ToolGuardrail` or `ToolCallJudge` raises and tools added later, all
under the one question. Name the tools the question was written for. The mark is the model
string as given, or `system:model_name` for a `Model` instance.

A grant answers before the reviewer, whatever order the capabilities are listed in, so a
granted call costs no review; a project's own `HandleDeferredToolCalls` answers after
both.

**Never answered in the run.** The tools in `NEVER_AUTO_APPROVED`, `create_routine`,
`update_routine`, `pause_routine`, the skill-authoring tools (`create_skill`, `update_skill`,
`disable_skill`, `enable_skill`) and django-ag-ui's `update_widget`, park for the person under a
name list, under `"all"` and in a grant: their approval card is the grant itself, or, for
`update_widget`, the call replaces a saved widget for good.

**Who answered is recorded.** Each answerer sets `DeferredToolResults.answered_by` and
`metadata[id]["answered_by"]`. `build_agent` always composes `AnsweredByMetadata`, which
copies the mark onto the call's `ToolReturnPart.metadata`, merged into a tool's own dict
metadata such as an MCP Apps record. `AuditEvent.answered_by` carries it for the call that
ran, and `LoggingAuditLogger` writes it as `answered_by=`. A project's own answerer gets
both by setting the same `metadata` key, `ANSWERED_BY_KEY`. A saved widget's button that
[runs on one click](widgets.md#one-click) is recorded as `host`.

!!! warning "A reviewer approves destructive calls in the person's place"
    The family's rule is that a destructive call runs only once a person approves it on
    its card. Listing a tool for the reviewer, or choosing `"all"`, departs from that
    rule: a model's `no` runs the call, and no person sees it. The reviewer never denies,
    so every call it does not clear still reaches the person, and the audit record names
    the reviewer for every call it cleared. It is a filter on what a person is asked, not
    a security boundary: a tool that destroys data, spends money or exposes secrets still
    needs its own authorization. A [connector](connectors.md)'s tool is the exception the
    reviewer never answers: only a person approves one, so a reviewer's approval of a
    connector call, even under `"all"`, fails the call.

## What a raising tool costs

Without a policy, a tool that raises ends the run. The transport emits
`RUN_ERROR`, the turn stops, and everything the model had already produced goes
with it — along with the results of every other tool in the same round. One
broken integration costs the whole answer.

`ToolFailurePolicy` changes what the failure stops, and nothing else. The call
comes back to the model marked failed, naming the tool, and the run carries on:

```python
config = AgentConfig(model="openai:gpt-4o")  # on by default
```

Turn it off so a raising tool ends the run again, or opt into detail:

```python
from django_spec_agents import ToolFailureConfig

AgentConfig(model=..., tool_failure=ToolFailureConfig(enabled=False))
AgentConfig(model=..., tool_failure=ToolFailureConfig(include_detail=True))
```

**`include_detail` is off by default, and the split is deliberate.** Whether the
run survives is a reliability question; whether the exception's text reaches the
model is a disclosure one. A traceback message can carry a query, a path or a
credential, and anything handed to the model is also handed to whatever renders
the transcript. The policy never redacts the operator's copy. Audit records the
exception it is handed in full ([what lands in a record](#what-lands-in-a-record)),
unless a capability [sorts after audit](#a-capability-that-sorts-after-audit) and
changes it, and whenever the policy converts a failure it first logs the
exception, with its traceback, to the `django_pydantic_agent.failure` logger. A
[connector's](connectors.md#what-is-written-about-a-failure) tool is the exception:
its error can quote a URL that holds a key, so the log line has the error's class
names and where it was raised, and no message or traceback.
That logger hears only about the failures the policy converts: nothing when
another capability recovered the call or answered for the model with its own
`ModelRetry` or `ToolFailed`, when an authorization refusal passes through, or
when the exception never reached the error hooks at all, as a tool's own
`ToolFailed` does not, nor its `ModelRetry` while it has retries left. A
tool's `ModelRetry` with no retries left does reach them, as
`UnexpectedModelBehavior` (from pydantic-ai 2.82 its subclass
`ToolRetriesExceeded`), so the policy converts it and logs it.

Three things worth knowing:

- **It hangs off `on_tool_execute_error`, not a `try` around the handler.**
  Pydantic-AI does not route control-flow exceptions to that hook —
  `SkipToolExecution`, `CallDeferred`, `ApprovalRequired`, the `ModelRetry`
  retry signal, or an explicit `ToolFailed`. So the approval gate above passes
  through untouched, and so does a `ModelRetry` while the tool has retries
  left. A hand-written `except Exception` would have caught `ApprovalRequired`
  and silently disabled the gate. The policy neither spends nor grants retries,
  but it does change what happens when a tool's own budget runs out: pydantic-ai
  raises `UnexpectedModelBehavior` in the last `ModelRetry`'s place from inside
  the call, which is routed to that hook, so the policy converts it like any
  other failure. The run continues with a failed result where without the
  policy it would end. A capability's `ModelRetry` is different: pydantic-ai
  checks its budget after every error hook has run, outside the policy's reach,
  so it still ends the run when the budget is spent.
- **It converts last.** It is pinned outermost and `build_agent` places it
  first, so its `on_tool_execute_error` runs after every other capability's
  (see [ordering](#ordering)). Every other error hook is handed the exception
  the tool raised, never the policy's redacted copy: a step recorder such as
  pydantic-ai-harness's `StepPersistence` logs the real failure, and a
  capability that recovers by returning a value answers before anything is
  converted. An earlier error hook that raises `ModelRetry` or `ToolFailed` in
  the exception's place has answered for the model, so that passes through
  unconverted. A `ModelRetry` passed through spends the tool's retry budget,
  and once that is spent the run ends with `UnexpectedModelBehavior`, which
  pydantic-ai raises after every error hook has run, so the policy never sees
  it. That is the opposite of a tool's own `ModelRetry`, above.
- **It spends no retry budget**, because `ToolFailed` deliberately doesn't.
  A model can call a persistently broken tool again; bound that with run-level
  `UsageLimits` rather than expecting this to stop it.

### A tool that has spent its retries

A tool that keeps raising `ModelRetry` is told to try again until its retry
budget (`AgentConfig.retries`) is spent.
Without the policy the next `ModelRetry` ends the run with
`UnexpectedModelBehavior`. With it, that exception is converted: the model gets
a failed result, the run continues, audit and the
`django_pydantic_agent.failure` logger record it (as `ToolRetriesExceeded` from
pydantic-ai 2.82), and the model is free to call the tool again.

**That default has a cost.** The tool keeps executing on later calls, so any
side effect it has repeats after its budget is spent. Two things bound it: the
model taking the failed result's "do not retry" at its word (with
`include_detail` off; with it on, the model gets the exception text and no such
instruction), and pydantic-ai's default request limit, which ends a run that
keeps calling. Set run-level `UsageLimits` when a tool's side effects matter.

To have a spent budget end the run, name the exception in `reraise`:

```python
from django.core.exceptions import PermissionDenied as DjangoPermissionDenied
from django_service_specs import NotPermitted, PrincipalUnavailable
from pydantic_ai.exceptions import UnexpectedModelBehavior

AgentConfig(
    model=...,
    tool_failure=ToolFailureConfig(
        reraise=(
            UnexpectedModelBehavior,
            DjangoPermissionDenied,
            NotPermitted,
            PrincipalUnavailable,
        ),
    ),
)
```

The example re-lists every denial the default set holds, so it assumes the
kernel is installed. Leave out the ones your project cannot raise, and add the
refusal class of any other stack your own tools call.

Two caveats:

- **`reraise` replaces the default set, it does not extend it.** The default is
  `django.core.exceptions.PermissionDenied`, and `NotPermitted` and
  `PrincipalUnavailable` from `django_service_specs` when the kernel is
  installed (the `[specs]` or `[mcp]` extra) ([a denial about a row is not a tool failure](#a-denial-about-a-row-is-not-a-tool-failure)).
  A tuple that leaves them out converts denials again, so re-list each one your
  project can raise. A denial about the caller is answered whichever base you
  list.
- **It ends the run for every `UnexpectedModelBehavior` a tool raises**, not
  only for its own spent budget: a tool that lets a sub-agent's exhausted
  budget propagate ends the run too. The two cannot be told apart by type or
  `__cause__`: both are `UnexpectedModelBehavior`, or both `ToolRetriesExceeded`
  from pydantic-ai 2.82, with a `ModelRetry` cause.

### A denial about a row is not a tool failure

A refusal that could tell the model a row exists ends the run, exactly as it
would with the policy off. A spec tool's refusal about the caller cannot, so it
reaches the model as a failed result and the run goes on.

**Answered, the run continues.** The model reads `The <tool> tool refused the
call: <message>`, where the message is the refusal's own, whatever
`include_detail` says, and the policy logs one warning line with no traceback:

- `django_service_specs.PermissionCheckDenied` with `stage` `"caller"`: a
  declared check's `has_permission` answered `False`, before any row was looked
  up. An outsider, or a run with no club, learns nothing by trying another id,
  and ending the run would cost the user the whole turn for a sentence the model
  can relay.
- The same class with `stage` `"scope"`: `has_scope_permission` refused the
  collection the call reads.
- `django_service_specs.PrincipalUnavailable`: the run's own user is a
  deactivated account, refused before any check.
- A refused [impersonation](impersonation.md), as a bare `NotPermitted`: the project's policy
  or the spec's `allow_impersonation=False` said no before anything was looked up.

Each is answered only when a `SpecToolset` tool's own spec raised it, which the
toolset vouches for. The same class from a function tool or a sub-agent ends
the run: such a tool may have looked a row up and dispatched as its owner, and
the refusal would then say the row exists.

django-spec-rest's `DRFPermissionCheckDenied` and
`DRFPermissionCheckNotAuthenticated` subclass `PermissionCheckDenied` and carry
its stage, `"caller"` from a DRF permission class's `has_permission` and
`"target"` from its `has_object_permission`, so a spec checked through
`DRFPermissionCheck` is answered the same way with nothing to configure.

**Ending the run**, in the default set:

- `PermissionCheckDenied` with `stage` `"target"`: `has_object_permission`
  refused the row the call acts on. Converted, it would leave the model free to
  call the same tool on the next id, and a refusal stays distinguishable from a
  missing row, so a sweep over ids turns the permission boundary into an
  existence oracle over rows the acting user cannot read, inside one turn,
  spending no retry budget, bounded by nothing `build_agent` sets.
- `PermissionCheckDenied` with no stage, built by hand: the stricter case.
- Any other bare `django_service_specs.NotPermitted`: a grant or a seeds carrier that does
  not cover the call, a service's own refusal, a `context_arguments` `build`'s
  refusal, or a check (a DRF permission class among them) that raises its own
  denial. None says which question it
  answers, so none can be told apart from a refusal about a row.
- `django.core.exceptions.PermissionDenied`, always. The
  [MCP bridge](integrations.md) raises it for a permission refusing the user
  (JSON-RPC `-32006`), whose stage the wire does not carry.

**Only the tool's own spec counts.** A service that dispatches
another spec inside its own call can let that spec's `PermissionCheckDenied`
propagate, and its stage answers a question about the inner call's rows, not the
tool's. `SpecToolset` re-raises a denial whose `spec` is not the tool's own as a
bare `NotPermitted` with the same message, so it ends the run. A
`PrincipalUnavailable` from a dispatch acting as someone else, such as a row the
service looked up, ends the run too: only the run's own deactivated user is
answered.

A tool of your own that calls into another stack may raise that stack's refusal
class, which is in none of the above. Name it in `reraise=`, with the two
classes above, to keep it exempt.

A missing row and a converted target denial would share an `outcome` — both are
`failed` — so the two are not told apart by the result's *shape*. They are still
told apart by its *words*: one says the row is not there and the other says the
tool failed. An oracle needs one bit, and a message is a place to find one.

The set is a project decision:

```python
ToolFailureConfig(reraise=())  # convert everything, denials included
ToolFailureConfig(reraise=(PermissionDenied, LookupError))
ToolFailureConfig(reraise=(PermissionDenied, NotPermitted, PermissionCheckDenied))
```

The last also ends the run on a caller's denial. A denial about the caller is
answered unless `reraise` names its own class, `PermissionCheckDenied` or
`PrincipalUnavailable` (or a subclass the error is): naming `NotPermitted`, its
base, is not enough, so a set that only adds a class to the default keeps the
answer. With the policy off (`enabled=False`) every denial ends the run.

## A run that loops

`AgentConfig.loop_detection` composes pydantic-ai-harness's `DetectLoops` (the
`[harness]` extra), which watches the run for the same tool call made again and again,
the same call returning the same result, two calls in turn, and the same text answered
over and over, and checks each streamed response for a passage that keeps repeating.

```python
from django_spec_agents import AgentConfig, LoopDetectionConfig

config = AgentConfig(model=..., loop_detection=LoopDetectionConfig(action="error"))
```

`action` decides what a loop costs:

- **`"nudge"`**, the default, tells the model which loop it is in and asks it to change
  its approach. The run carries on, so a model that ignores the nudge still needs a usage
  limit or a spend limit to stop it.
- **`"error"`** ends the run with `LoopDetectedError`, an `AgentRunError`, so it ends the
  way any run that raises does. A child session reports it to its parent as `failed`,
  its text naming the loop: `The run was stopped in a loop (<pattern>):` and the
  loop's description, with the tools involved.

Each threshold is how many repeats make a loop: `repeated_call_threshold` (5) the same
call within the last `window` (10) calls, `repeated_result_threshold` (3) the same call
returning the same result, `alternating_calls_threshold` (3) A-B cycles, and
`repeated_text_threshold` (3) responses with the same text and no tool call. `None` turns
that check off. A tool polled on purpose with unchanging arguments is a loop to these
checks, so raise or turn off the thresholds it trips. `stream_checks=False` drops the
checks within a response.

A named agent's [standing duty](named-agents.md#what-disables-it) is always held to these checks,
with `action="error"` and the thresholds you set here, or the defaults when you set none.

## Spend limits

`AgentConfig.spend_limits` composes pydantic-ai-harness's `SpendLimits` (the
`[harness]` extra). Each response's price is added to every budget's counter, and once a
counter is spent the next model request is refused with `SpendLimitExceeded`.

```python
from decimal import Decimal

from django_spec_agents import AgentConfig, SpendBudget, SpendLimitsConfig
from django_spec_agents.contrib.store.default_spend_store import DefaultSpendStore

spend_store = DefaultSpendStore()  # built once, shared by every run

config = AgentConfig(
    model=...,
    spend_limits=SpendLimitsConfig(
        store=spend_store,
        budgets=[
            SpendBudget("run", usd=Decimal("1"), window="run"),
            SpendBudget("user_day", usd=Decimal("5"), window="day", per_user=True),
            SpendBudget("mount_month", usd=Decimal("500"), window="month", warn_at=0.8),
        ],
    ),
)
```

A budget's `window` is one `run`, one `conversation`, a UTC `day` or `month`, or the
`total`. `per_user` counts each acting user (`AgentDeps.user`) apart; every run with no
authenticated user shares one `anonymous` counter, except a named agent's
[standing duty](named-agents.md#its-charter), which counts under the agent. Without it, the whole mount shares one
counter, as long as the same `store` holds it. A budget with neither `usd` nor `tokens`
only counts.

`SpendLimitExceeded` subclasses `UsageLimitExceeded`, so a tripped spend limit ends a run
the way a usage limit does: a child session reports it as `budget`. The request that
crosses the line completes, and concurrent runs can each find a budget unspent and pass
it together, so a ceiling bounds spend rather than capping it exactly.

A response is priced from the `genai-prices` registry. `price` prices it first, for a
self-hosted model or a negotiated rate; return `None` to fall through to the registry. A
model the registry does not know costs nothing in dollars unless `price` covers it.

The `store` is a harness `BatchSpendStore`. `DefaultSpendStore` keeps the counters in the
store app's tables, so every worker on the database enforces one budget (see
[Storage](storage.md#spend-counters)). The harness's `InMemorySpendStore` counts each
process on its own.

## Ordering

Each capability here declares its own place through `get_ordering()`, and
pydantic-ai's `CombinedCapability` sorts them topologically. Do not rely on list
order among innermost capabilities: it is not always kept. Add your own to `AgentConfig.capabilities` in any
order; `build_agent` positions its own around them.

- **Audit is innermost**, the capability closest to the tool: its
  `before_tool_execute` runs last, and its `on_tool_execute_error` and
  `after_tool_execute` run first. So the record carries the arguments after
  the rewrites of every capability that is not innermost, and a call one vetoes
  never reaches audit's `before_tool_execute`. Another innermost one may
  [sort after audit](#a-capability-that-sorts-after-audit).
- **The failure policy is outermost**, and `build_agent` places it first, which
  keeps it outside other outermost capabilities. pydantic-ai runs error hooks
  innermost first, so the policy's runs last.
- **The guard is orthogonal.** It touches only `prepare_tools`, before any call
  is made.

Composing these by hand rather than through `build_agent`, put
`ToolFailurePolicy` before any other outermost capability.

### A capability that sorts after audit

A capability that sorts after audit **runs between audit and the tool**. Only an
innermost one can, and whether it does is not promised: it can change with how many
capabilities the agent has, and with whether this one is in `AgentConfig.capabilities` or
passed to a single run. Say it in the capability's own `get_ordering()`, which holds wherever it
is composed:

- `CapabilityOrdering(position="innermost", wraps=[AuditCapability])` keeps it ahead of audit;
- `CapabilityOrdering(position="innermost", wrapped_by=[AuditCapability])` places it inside.

**The rule: what such a capability does can reach the record, through any of
its hooks, and the record is then not the tool's own.** The examples below were
measured with real agent runs; they are examples, not a list of the only ways.

- **Through its `before_tool_execute`,
  `on_tool_execute_error` and `after_tool_execute`.** A record misses its
  argument rewrite; records a `ModelRetry` its `before_tool_execute` raises as
  a failure, though the tool never ran; records its recovery as a success,
  measuring the recovered value, and an exception it raises in place of the
  tool's; records a `ModelRetry` its `after_tool_execute` raises as a failure,
  though the tool succeeded; measures its result rewrite; and times its hooks
  with the tool.
- **Through its `wrap_tool_execute`, when the tool raised
  `ModelRetry` or `ToolFailed`.** pydantic-ai routes both past every error and
  result hook, audit's included, so the record is whatever this wrapper hands
  back. A record carries its rewrite of the failure's message, as
  pydantic-ai-harness's `result_guard` does; records its recovery as a
  success; and records an exception it raises in their place. If it runs the
  tool again, the record describes the later run alone, and the run that
  failed has none; if a capability ahead of audit refuses that rerun, the
  record pairs the first run's arguments with the refusal, timed across both.
- **A rerun by its `wrap_tool_execute` after a failure audit's
  error hook saw, or after a success.** Audit's own hook settled the first
  run, so the tool gets one record, of that run. Reruns it makes
  concurrently, as through `asyncio.gather`, share one record, which can pair
  one run's arguments with another's result.

A veto it raises is still not recorded, because a
`SkipToolExecution` is a call that did not execute.

**A capability that is not innermost is unaffected**: it sorts ahead of audit.
pydantic-ai-harness's tool guardrail and tool-call judge are innermost, so either
may sort after audit. To fix one's place, subclass it and return the ordering above. After audit,
a guardrail's `retry` verdict is recorded as a failure, a `retry` from its
`result_guard` turns the tool's success into a failure, and its
`result_guard`'s `replace` is what the record measures. Its `result_guard`
also screens the message of a tool that raised `ModelRetry` or `ToolFailed`,
from its wrapper, so a `replace` there is the message the record names.

### Why audit needs all four hooks

pydantic-ai runs every capability's `before_tool_execute`,
`on_tool_execute_error` and `after_tool_execute` inside the
`wrap_tool_execute` chain. A wrapper that recorded only what it saw would
therefore record a failure another capability recovers from as a success, a
vetoed call as a failure, the arguments before a rewrite and the result after
one, and other capabilities' hooks in the duration.

For everything that sorts ahead of it, audit records the tool's own outcome,
because it observes the tool from all four hooks. Its `before_tool_execute` captures the arguments and the start, its
`on_tool_execute_error` the tool's exception, and its `after_tool_execute` the
tool's result. Its wrapper is the only one that writes the record, once per
execution, as it exits, preferring what the hooks captured over what it saw
itself. The wrapper encloses every hook, and the captures are what keep the
record the tool's. The arguments and the start come from `before_tool_execute`
alone: the wrapper takes neither, because a call that never reached that hook
never ran the tool and is not recorded. Each call's captures belong to
that call, so parallel calls in one run and concurrent runs of one agent never
read each other's, nor does a tool that runs another agent composed with the
same capability, nor does a code-mode script that calls tools inline. Reruns that a capability sorted after audit makes
concurrently, inside one call, are one call to audit, and share its captures.

Full signatures in the [policy reference](reference/policy.md).
