# Integrations

Three optional extras, all lazily imported — the base install stays slim and
none of these dependencies is pulled unless configured.

Two of them are **bridges**: `[specs]` and `[mcp]` expose specs you have
already declared as agent tools, so you don't re-declare your API as `@tool`
functions. Both make the agent act as the **logged-in user** — the request is
carried into every call, so your existing permission checks apply exactly as they
would over HTTP.

The third, `[harness]`, is a different shape: it brings in ready-made
**capabilities** (compaction, agent skills, step persistence and more) that plug
into the same `AgentConfig.capabilities` seam this package's own audit and
tool-guard capabilities use.

## Which bridge?

| | `[specs]` | `[mcp]` |
| --- | --- | --- |
| Path | `django-service-specs` spec → tool, in process | `django-spec-mcp` registry → toolset, in process |
| Needs an MCP server | **No** | Yes (but no network hop) |
| Use when | The agent is the consumer, and you have specs | You already run an MCP server and want the same tools in the agent |

If you have `ServiceSpec` / `SelectorSpec` objects and no MCP server, take
`[specs]`. If you already run an MCP server for external clients, take
`[mcp]` and get the identical tool surface without standing up a second one.

## `[specs]` — specs as tools

```bash
pip install django-spec-agents[specs]
```

`build_spec_capability(specs, exclude_names=…)` returns a `SpecCapability` over
the specs. It takes no request: who acts is read at run time from
`ctx.deps.principal` where the run has one, as a [named agent's](named-agents.md)
and an [impersonated](impersonation.md) one do, and `ctx.deps.user` otherwise, so an agent built once serves every caller. Each call runs
through the kernel's transport-neutral dispatch and enforces the spec's own
`permissions`.

Every spec passed here must declare `permissions`. A spec with `permissions=None`
makes `build_spec_capability` raise `ImproperlyConfigured`, rather than exposing a
tool anyone can call, because off HTTP there is no view or project default to
inherit. This function has no switch for that. A project migrating a large
registry builds `SpecCapability` itself with `require_permissions=False`, which
turns the refusal into an `UnguardedSpecWarning`, and until a spec declares
permissions the model can call it ungated.

Choosing the capability over a bare toolset is deliberate. The tool-set
conventions (list-tool `page` / `limit` / `ordering`, and the error contract)
live on `SpecToolset.get_instructions()`, so they reach the model either way and
the capability *delegates* rather than re-emitting them. What wrapping buys is
the capability seam itself —
`defer_loading`, and a uniform place to compose spec tools alongside audit and
guard.

A tool's input schema asks for what a call needs. A selector parameter with no
default, which the toolset does not fill, is listed in `required`, and a
single-item service advertises the lookup its target is resolved through, so a
tool changing one row names the `pk` that picks it. A call that leaves such an
argument out is a `ModelRetry` naming it, ``Missing required argument(s): `pk`.``,
so the model supplies it on the next turn rather than the run ending on the
selector's `TypeError`. The `[specs]` route does both, and
the `[mcp]` route asks for the same arguments and retries the same omission.
That includes a spec's [context arguments](spec-tools/quickstart.md#a-scope-the-spec-reads-from-its-view)
and [`raw_values`](spec-tools/quickstart.md#raw-values-to-compute-from). Only `[specs]` adds the line
that tells the model when to ask for raw values.
The extra is floored where a parameter a `kwargs=` provider
declines, and the model left out, is retried the same way rather than reaching
the selector, and where a selector parameter the toolset takes out of every
call, a list selector's `page` or `limit`,
makes `build_spec_capability` raise `ImproperlyConfigured` rather than
advertising an argument whose value never arrives, and where a spec's
`kwargs=` key named like a Validator field, or a target selector's named like a
Validator field or a read, is served as a namesake, the field or read asked of
the caller unless `input_data` fills it and the provider's value passed to its
own seat, rather than the spec refused.

### Declaring specs once

`specs` takes either a `name -> spec` mapping or a **spec registry** —
the kernel's `SpecRegistry`, the single declaration site for a project
exposing the same specs over more than one transport:

```python
from django_spec_agents.integrations.build_spec_capability import build_spec_capability

capability = build_spec_capability(registry)
```

The registry is matched **structurally**, through a `SpecSource` Protocol
declaring only `specs() -> dict`. The package root names no kernel type and
depends on `pydantic-ai-slim` alone; the kernel arrives only with the extra.

If you are writing a transport, normalise with `resolve_spec_mapping()` before
you touch the argument. Iterating a registry yields `RegisteredSpec` **records,
not names** — so a transport that reserves tool names by iterating the raw
argument fills its collision set with dataclasses and silently stops detecting
duplicates:

```python
from django_spec_agents.integrations.resolve_spec_mapping import resolve_spec_mapping

specs = resolve_spec_mapping(source)  # mapping or registry -> mapping
seen.update(specs)  # names, as intended
```

## `[mcp]` — an MCP registry as a toolset

```bash
pip install django-spec-agents[mcp]
```

`MCPToolset` bridges a [django-spec-mcp](https://github.com/Artui/django-spec-mcp)
server's registry through its public in-process surface (`list_tools` /
`acall_tool`), so the kernel's argument validation and the spec's permissions
apply as they would over HTTP — without the network hop and without reaching
into handler internals. The extra installs django-spec-mcp, which brings the
kernel; it brings no Django REST Framework, and the bridge imports none.

```python
from django_spec_agents.integrations.mcp import MCPToolset

toolset = MCPToolset(server, request, exclude_names=frozenset(registry_names))
```

Import it where the agent is built, never at a module a host import reaches:
django-spec-mcp needs a ready app registry to import.

The bridge calls as `request.user`, or as `ctx.deps.principal` in a run that has one:

- In a [named agent's](named-agents.md) run, a spec's permissions are asked of the agent and of
  the person, and the first refusal refuses the call. A tool either may not use is left out of the
  listing where the server sets `SPEC_MCP["FILTER_LISTINGS_BY_PERMISSIONS"]`; without it the
  tool is offered, and the call refused.
- In an [impersonated](impersonation.md) run, a tool runs as the subject. The run is offered no
  tool while `SERVICE_SPECS_IMPERSONATION_POLICY` refuses it.

A refused call ends the run unless the server answers denials as results: see
[Error semantics](#error-semantics).

Tool schemas come from the server's own `tools/list` rather than being
re-derived locally, so the bridge advertises the **same** `inputSchema` the
HTTP transport would — including a paged list tool's pagination arguments and
the `additionalProperties` policy.

That schema asks for what a call needs. A read the spec declares
`required=True` is listed in `required`, and a service tool also advertises the
target lookup its row is resolved through, so a tool changing one row names the
`pk` that picks it. `[specs]` builds its schemas the same way, so one spec asks
a model for the same arguments by either route. A paginated list selector
reading `page` is refused at registration, as `[specs]` refuses it
when the toolset is built, so one spec is served by both routes or refused by
both.

A call hands the model the result's `structuredContent`, which django-spec-mcp
sends as an object: a list result as `{"items": [...]}`, as `[specs]` hands the
same spec's rows. A result carrying none is read from its one text block,
parsed as JSON: a scalar, which has no object form, so a tool counting rows
hands the model `3`, and any result of a tool registered with
`include_structured_content=False`. Text that is not JSON is handed on as it
is, and content that is not one text block, such as an image, as its blocks.

A call's `call_context` is built by django-spec-mcp, not by this package, so the
transport a spec reads off it (`call_transport(call_context)`) is whatever the
installed django-spec-mcp stamps. A bridged call reads `"mcp"`, the
`MCP_TRANSPORT` django-spec-mcp stamps from 0.10.0.
It is never `"agent"`: that value, `AGENT_TRANSPORT`, is what `[specs]` stamps on a
call it serves in process, so a spec written to branch on the transport sees a
different one on each route.

### Interactive views (MCP Apps)

A tool registered with `ui=UIToolMeta(...)` links to a `ui://` view. The bridge keeps the
tool's `_meta` and acts on `_meta.ui`:

- A tool whose `visibility` is a list without `"model"` (`["app"]`) is not offered to the
  model: the view's own page calls it.
- A call to a tool with a `resourceUri` returns the value as before, wrapped in a
  `ToolReturn` whose metadata holds an `mcp_app` record (`resource_uri`, `tool_input`,
  `result` in wire form, `toolset_id` `"mcp"`). pydantic-ai's AG-UI adapter turns it into
  the `mcp-apps` activity; the record is never sent to the model.
- `call_tool_for_app(name, arguments)` and `read_resource_for_app(uri)` are what the
  endpoint your frontend relays the page's requests to calls, with pydantic-ai's
  signatures. The first answers `-32602` for a tool whose visibility omits `"app"`. Both
  run as the request's user and return the wire result, or a `JsonRpcError` for a protocol
  fault.
- A page belongs to the person looking at it, so both methods run as the request's user after
  a named agent's run too. An impersonated run returns no `mcp_app` record: the page would
  show the subject's data and act as the member of staff.

### A tool that cannot run now

A service's `affordances` can say when the operation is possible at all: a
condition written as a callable reads only the user and the request, never the
call's arguments, so while it is unmet every call is refused. django-spec-mcp
leaves such a tool out of `tools/list`, and whether one is unmet can change
mid-run. So the bridge lists definitions **once** per request, every tool the
user may see included, and on **every step**:

- offers only the tools the server would list right now, asking it through
  `MCPServer.aunavailable_tools`, so a tool that becomes
  available mid-run is offered from the next step without listing again;
- names each tool it left out in the toolset's instructions, with the reason
  its condition gives, so a model asked for one says why rather than guessing
  or denying the operation exists:

```text
- These operations exist but cannot be performed right now, so they are not among your tools. If the user asks for one, say it is unavailable at the moment and give the reason listed for it, rather than guessing why:
  - `close_books`: The books are closed.
```

That is word for word what `[specs]` says for the same spec, so the model
is taught one sentence whichever way a spec is exposed. A server declaring no
such condition adds nothing to the instructions and no thread hop per step.
Nothing here is an authorization decision: the call enforces every condition,
so a tool whose condition flips between the step offering it and the call is
refused with its code, as below.

### Error semantics

The bridge follows MCP's protocol-vs-tool boundary, which decides whether the
model gets to recover:

- a fault in the request the model produced → `ModelRetry`, so the model retries
  with the field errors fixed, or with a real name (the retry lists the tools
  this toolset advertises), instead of the run dying. django-spec-mcp answers
  arguments it refuses with a tool-level `validation_error` result, and an
  unknown tool name on JSON-RPC `-32602`; the bridge retries both. The retry is
  the server's message, then its field detail as JSON, unless the message
  already names every field in the detail, nested ones included, in which case
  the detail is left off rather than read twice. A detail is sent whole or not
  at all, so `Invalid arguments: {"a": ["Expected an integer."]}` keeps it,
  since that message names nothing. A reason under no field, which the server
  writes under the kernel's `NON_FIELD_ERRORS` key (a bare `DispatchError`, say),
  is kept unless the message quotes it. Refused arguments include a required
  read the call left out, which the model reads as
  ``Missing required argument(s): `pk`.``, word for word what `[specs]`
  raises for the same call. They also include a `shapes` value (a `fields`
  selection, say) the spec's presenter refuses while rendering, which the
  server answers as a `validation_error` naming the argument and quoting the
  presenter's reason; on a paged tool the likeliest one is a selection written
  against the page envelope rather than one item;
- a tool-level `input_required` result → `ModelRetry` naming the arguments to
  add on the next call. In process the server has no client to ask, so a
  service's `AdditionalInputRequired` for inputs its spec declares arrives this
  way;
- every other tool-level failure (`service_error`, `not_found`, a timeout, an
  oversized result) → `ToolFailed`, so the model reads the sentence and adapts,
  no retry budget is spent, and the call is recorded `outcome="failed"` for
  anything streaming the run;
- a permission refusing the user (`-32006`) → Django's `PermissionDenied`,
  which the [tool-failure policy](policy.md#a-denial-about-a-row-is-not-a-tool-failure)
  passes through by default, so the run ends. The wire carries no stage, so a
  refusal of the caller cannot be told from one of a row, and converted, a
  refusal would leave the model free to try the next id;
- a tool-level `permission_denied` result → `ToolFailed`, so the call fails,
  the run goes on, and the model reads the refusal's own message as the
  tool-failure policy words a denial of the caller in process:
  `The close_books tool refused the call: Only the treasurer may close the books.`
  django-spec-mcp (0.23.0 on) sends this result instead of `-32006` for a
  refusal after the `scopes` check when the server opts in, with
  `SPEC_MCP["DENIALS_AS_TOOL_ERRORS"]`, `build_mcp_config(denials_as_tool_errors=True)`
  or `register_tool(denials_as_tool_errors=True)` for one tool. A deactivated
  or unavailable caller is still answered `-32006`, so that run still ends. The
  server's choice decides for the agent: a refusal of a row then fails the call
  rather than ending the run, and so does a `PermissionDenied` the service
  raises itself, which `[specs]` lets end the run. A policy `reraise` naming a
  denial class does not reach this result either, since it arrives as
  `ToolFailed`;
- every other protocol fault → `RuntimeError`: nothing the model can rewrite
  its way out of. These are auth, rate limits, and an internal error
  (`-32603`). The last is also the answer to a service asking, through
  `AdditionalInputRequired`, for an input its spec does not declare in
  `reads=`: no answer could reach the service, so declare every input a service
  may ask for. The tool-failure policy converts a `RuntimeError` into a failed
  call, so the run goes on.

A refusal keeps what names it. `ToolFailed` carries a single string, so when
the server serves an affordance refusal's `code`, it rides as a suffix on the
sentence:

```text
The books are closed. (code: books_closed)
```

That is word for word what `[specs]` produces for the same refusal raised in
process, so a spec reads the same to the model whichever way it is exposed,
and the code matches the one a row's `affordances` answer advertised. The
suffix is written for the model and for a person reading the tool call; a
program that needs the code reads it from the server's result, or on the
`[specs]` route off the exception through `translate_exception`, rather than
parsing it out of the sentence.

Bridged tools also carry destructiveness into the [tool guard](policy.md): the
bridge maps each tool's annotations onto `DESTRUCTIVE_METADATA_KEY` the way MCP
reads them, where `destructiveHint` defaults to true and means something only on
a tool that is not read-only. A tool is marked unless `readOnlyHint` is true or
`destructiveHint` is false, so a service tool is destructive, a selector tool is
not, and a mutation registered with `annotations={"destructiveHint": False}` is
not either. A tool listed with no `annotations` says nothing and is not marked. The
annotations themselves also ride in `metadata["annotations"]`, where a consumer such as
django-ag-ui's read-only filter finds `readOnlyHint`.

A service's own confirmation (`AdditionalInputRequired`) is the `input_required`
retry above, which the model can answer itself, on this route and on
`[specs]` alike. A selector's request does not agree: django-spec-mcp builds no
input round for a selector, so it arrives as a service error, and so as
`ToolFailed` here, where `[specs]` raises `ModelRetry`. It is not an approval gate: see
[what is gated, and what is not](policy.md#what-is-gated-and-what-is-not).

## `[harness]` — upstream capabilities

```bash
pip install django-spec-agents[harness]
```

The other two extras bridge *your* API into the agent. This one is different: it
pulls in [`pydantic-ai-harness`](https://github.com/pydantic/pydantic-ai-harness),
a library of ready-made **capabilities** — the same seam this package's own audit
and tool-guard capabilities use. Nothing here wraps or re-implements them; you
construct one and hand it to `AgentConfig`:

```python
from pydantic_ai.capabilities import CompactionThreshold
from pydantic_ai_harness.compaction import SlidingWindowCompaction

config = AgentConfig(
    model=...,
    capabilities=[CompactionThreshold(fraction=0.8), SlidingWindowCompaction(keep_messages=40)],
)
agent = build_agent(registry, config)
```

That is the whole integration. `capabilities` takes live instances (never dotted
paths), so a harness capability, a first-party one, and your own all compose the
same way, and pydantic-ai orders them by their own `get_ordering()`.

The examples in this section need `pydantic-ai-harness` **0.81 or newer**, the first
release whose compaction strategies leave the trigger to `CompactionThreshold`. On
0.80 or older, a strategy takes its own trigger (`max_messages`, `max_tokens` or
`max_fraction`) and there is no threshold to add.

!!! warning "Version-sensitive"
    `pydantic-ai-harness` is 0.x and its minors may break, the `StepStore`
    protocol among them. Even so, the `[harness]`
    extra declares a **floor and no upper bound** (the number is in
    `pyproject.toml`). A one-minor ceiling over an upstream that releases this
    often made the package unresolvable on every harness release, whether or
    not anything broke. Three checks stand in for it instead:

    - **The lock** pins the harness and pydantic-ai every CI job runs against,
      and is moved to the newest deliberately rather than left to drift.
    - **The `lowest declared versions` job** runs the suite on every pull
      request against the oldest harness the extra allows, so the floor stays
      true.
    - **The weekly `upstream drift` run** ignores the lock, resolves the newest
      harness and pydantic-ai the extras allow, and runs the suite, so a
      breaking release is found by a scheduled job rather than by you.

    Recent harness releases pin `pydantic-ai-slim` to one exact release, so
    with `[harness]` installed the harness version you resolve also decides
    your pydantic-ai version.

### Long runs: compaction

A tool-heavy run grows its message history until it crowds the context window.
The `compaction` module trims it. Two capabilities share the work, since a strategy
alone compacts only after a request has overflowed the window:

- **`CompactionThreshold`** (from `pydantic_ai.capabilities`) decides *when*. It asks
  for a compaction once the history passes a share of the model's context window
  (`fraction=`) or a number of tokens (`tokens=`). With neither, the fraction is
  `0.85`. Pydantic AI has no message-count trigger, so there is no `max_messages`.
- **A strategy** from `pydantic_ai_harness.compaction` decides *how*. The choice is
  mostly about cost:

| Strategy | Cost | What it does |
| --- | --- | --- |
| `SlidingWindowCompaction(keep_messages=40)` | free | Leaves out the oldest messages and keeps the newest 40, with the first user message. A tool-call and its tool-return stay together. A note says how many were left out. No model calls. |
| `ClearToolResults(keep_pairs=3)` | free | Keeps the conversation shape but blanks the results of all but the newest three tool calls. Old tool *results* are usually the bulk of the tokens. |
| `SummarizingCompaction(keep_messages=20)` | **a model call** | Replaces the older messages with an LLM-written summary and keeps the newest 20. It summarizes with the agent's own model unless `model=` names another. |
| `TieredCompaction(tiers=[...], target_fraction=0.5)` | varies | Runs its `tiers` in order, cheapest first, and stops once the history fits `target_fraction` of the window (or `target_tokens`). |

Start with `SlidingWindowCompaction`: it is free and transparent. Reach for
`SummarizingCompaction` only when losing the old turns outright actually hurts,
since it spends a model call on every compaction. To escalate, order the tiers
cheap to expensive:

```python
from pydantic_ai.capabilities import CompactionThreshold
from pydantic_ai_harness.compaction import ClearToolResults, SummarizingCompaction, TieredCompaction

config = AgentConfig(
    model=...,
    capabilities=[
        CompactionThreshold(fraction=0.8),
        TieredCompaction(
            tiers=[ClearToolResults(), SummarizingCompaction(keep_messages=20)],
            target_fraction=0.5,
        ),
    ],
)
agent = build_agent(registry, config)
```

A fraction needs a known context window. When the model's profile has none, the
threshold does not compact and warns once. Set `context_window=` on the
threshold, or use `tokens=`.

A threshold with `capability=` asks only that strategy. This clears old tool
results at 70% and leaves the summary for 90%:

```python
from pydantic_ai.capabilities import CompactionThreshold
from pydantic_ai_harness.compaction import ClearToolResults, SummarizingCompaction

clear = ClearToolResults()
config = AgentConfig(
    model=...,
    capabilities=[
        CompactionThreshold(fraction=0.7, capability=clear),
        CompactionThreshold(fraction=0.9),
        clear,
        SummarizingCompaction(keep_messages=20),
    ],
)
agent = build_agent(registry, config)
```

A compaction is not silent. Before a strategy runs, pydantic-ai emits a
`CompactionStartEvent`, and after it a `CompactionEndEvent`, both from
`pydantic_ai.messages`. Each kept compaction is also on `AgentRunResult.compactions`,
and the history carries the strategy's note as a `CompactionPart`. A transport
that wants to tell the user "earlier turns were condensed" reads those events.
A custom strategy is a capability with a `compact_history(ctx, request)` hook.
The old `CompactionStrategy` protocol is gone.

### Progressive disclosure: agent skills

A *skill* is a folder with a `SKILL.md` — a name, a description, and a body of
instructions. `Skills` discovers them and exposes each as a **deferred**
capability: the model sees only the name and description up front, and the body
loads into context if it selects that skill. A dozen skills therefore cost a
dozen one-line descriptions, not a dozen instruction blocks.

`Skills` reads `SKILL.md` front matter with PyYAML, which the `[harness]` extra
does not install. Add `pip install "pydantic-ai-harness[skills]"`.

```python
from pydantic_ai.workspaces import LocalWorkspaceBackend
from pydantic_ai_harness.skills import Skills

config = AgentConfig(
    model=...,
    capabilities=[Skills("skills", workspace=LocalWorkspaceBackend("/srv/app"))],
)
agent = build_agent(registry, config)
```

`Skills` reads its libraries from a workspace at the start of every run. Here
`workspace=` names the application's own files, so `"skills"` is
`/srv/app/skills` and the agent needs no workspace of its own. Without
`workspace=`, the run's workspace is read, and a run that has none fails at its
start. `directories` takes one path or several. Discovery scans *immediate*
child directories for a `SKILL.md`, so `/srv/app/skills/summarise/SKILL.md`
registers a skill named `summarise`. A frontmatter `name` is optional. When
present it has to match the directory name, or the run skips that skill with a
warning.

`include` / `exclude` select by exact skill name — and are **validated against
what was actually discovered**: `exclude={"draft-only"}` fails the run when no
such skill exists, rather than silently excluding nothing. That is the behaviour
you want (a typo'd name fails loudly), but it does mean a selection list and a
skills directory have to be kept in step. Pass `unknown_names="skip"` to ignore a
name no library has.

!!! note "Instructions only"
    `Skills` loads the `SKILL.md` body and nothing else, and it never runs a
    bundled script. With `read_files=True` the model also gets a tool that reads
    the text files in a skill it has loaded.

Each skill becomes one capability whose `id` is the skill name, which is what a
client needs to show "using skill X". To list a library outside a run, call
`await skills.load(backend)`: it returns a catalog of the skills found and the
ones skipped.

### Also available

`step_persistence` (used by [`DefaultStepStore`](storage.md)), `sub_agents`,
`code_mode`, `tool_output_limits`, `guardrails`, `file_system`, `shell` and
`ManagedPrompt` (the `logfire` extra) all compose the same way. None of them need
support from this package — if it is a pydantic-ai capability, `capabilities=[...]`
takes it.

## Name collisions

Both bridges take `exclude_names`, and precedence is fixed: the `@tool` registry
wins, then the MCP server's, then spec tools. A duplicate that slipped through would make
pydantic-ai raise `UserError` at run time, so the excluded set is threaded
through composition instead.

Full signatures in the [integrations reference](reference/integrations.md).
