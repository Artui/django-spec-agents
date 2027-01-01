# Saved widgets

A widget is a surface an agent drew: a card, a chart, a table. Its data came from tool
calls the model made. To show the same widget tomorrow, or to another person, the calls
run again with no model in the loop, each as the person who is looking.

This package holds the abstract models a widget is stored in, the rules for saving one, and
a compiler that writes a widget's recipe, and the steps of a refresh: making one saved call,
computing the widget's values from what the calls answered, and putting them into its data.
It also records which tool each button calls, and runs one click. The routes that save, list
and refresh widgets, and that take the clicks, are the host's.

## Storing a widget

`AbstractWidget` and `AbstractWidgetPin` are abstract models. Subclass both, and add what
your app needs, such as the owner and the tenant:

```python
from django.conf import settings
from django.db import models
from django.db.models import Q

from django_spec_agents.widgets.abstract_widget import AbstractWidget
from django_spec_agents.widgets.abstract_widget_pin import AbstractWidgetPin
from django_spec_agents.widgets.types.widget_policy import WidgetPolicy
from django_spec_agents.widgets.types.widget_scope import WidgetScope


class Widget(AbstractWidget):
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)

    @classmethod
    def widget_policy(cls):
        return AppWidgetPolicy()


class WidgetPin(AbstractWidgetPin):
    widget = models.ForeignKey(Widget, on_delete=models.CASCADE)


class AppWidgetPolicy(WidgetPolicy[Widget]):
    def visible(self, request):
        mine = Q(scope=WidgetScope.PERSONAL, owner=request.user)
        return Widget.objects.filter(mine | Q(scope=WidgetScope.SHARED))

    def can_write(self, request, widget):
        return widget.owner_id == request.user.pk

    def new_widget(self, request):
        return Widget(owner=request.user)
```

A widget holds the A2UI operations that draw one surface, the id of the component catalog
they were drawn with, its recipe, the tools [its buttons](#buttons) call, its scope, its mode, a `version` that each save raises,
and who saved it and when. A pin is one viewer's: who pinned a shared widget, and where,
changes nothing for anyone else.

`WidgetPolicy` is yours to write. Its first three methods have no default:

| Method | Answers |
| --- | --- |
| `visible` | the widgets this caller may see |
| `can_write` | whether this caller may save this widget |
| `new_widget` | an unsaved widget with your own fields set |
| `allows_shared_snapshot` | whether this caller may share this snapshot: `False` unless you change it |
| `keeps_viewer` | whether anyone would still see this widget once it is [taken back](#sharing-it-later-and-taking-it-back): `True` unless you change it |
| `refresh_interval` | the shortest time between one viewer's refreshes: 60 seconds unless you raise it. Read it through `widget_refresh_interval`, which never answers less and refuses an async one |
| `managed` | [who manages this widget](#who-manages-a-widget), to label it with: `None` unless you change it |

Add the package's opt-in app to `INSTALLED_APPS`, as for
[user skills](skills.md#refusing-a-model-with-no-policy-at-startup). Its system check then
fails while an installed model has no policy:

| Id | When |
| --- | --- |
| `django_spec_agents.E004` | An installed `AbstractWidget` subclass's `widget_policy()` returns `None`, which is `AbstractWidget`'s default |

### Live widgets and snapshots

| Mode | Data | Recipe |
| --- | --- | --- |
| `WidgetMode.LIVE` | computed again for each viewer | needs one |
| `WidgetMode.SNAPSHOT` | stays as it was saved, dated by `saved_at` | has none |

The mode is fixed when the widget is first saved. To change it, save a new widget.

A live widget's recipe must account for all of its data. Each value sits under exactly one
pointer, either in `paths`, which is computed again, or in `frozen`, which keeps the saved
value. What may be shared follows from that:

| | Personal | Shared |
| --- | --- | --- |
| live, every value bound to a path | saved | saved |
| live, with a frozen path | saved | refused: each viewer would see the saver's value |
| snapshot | saved | refused, unless `allows_shared_snapshot` allows it |

A bound path must read a call: one with no call, or an expression that never reads `calls`,
is refused, so freeze it instead. Past that, an expression can hold a constant. The checks
catch copies of the chat's data, but they cannot prove there are none. So let a person review
a recipe before it is shared.

### Saving

```python
from django_spec_agents.widgets.save_widget import save_widget
from django_spec_agents.widgets.types.widget_draft import WidgetDraft
from django_spec_agents.widgets.types.widget_mode import WidgetMode


def save(request, title, operations, recipe, widget=None):
    draft = WidgetDraft(
        title=title,
        scope=WidgetScope.PERSONAL,
        mode=WidgetMode.LIVE,
        operations=operations,
        recipe=recipe,
    )
    return save_widget(AppWidgetPolicy(), request, draft, widget)
```

With `widget`, the draft becomes the next version of its stored row, which is locked until
the save ends and which the policy's `can_write` is asked about first. A `widget` whose row
is gone is refused with `WidgetWriteRefusedError`. Unsaved changes on the `widget` you pass
are not saved. `save_widget` raises
`InvalidWidgetError`, whose `field` names the part at fault, or `WidgetWriteRefusedError`, a
`PermissionDenied`, when the policy says no. The database work is synchronous, so an async
caller uses `sync_to_async`. Saving and loading never evaluate the recipe, which
[`compile_recipe`](#compiling-a-recipe) writes and proves first.

With a read replica, the `widget` you pass may have been read from it. Its row is still read,
locked and written on the database `router.db_for_write` names for it, so the replica is not
asked about it, and the returned row comes from there. `change_widget_scope` does the same, and
`save()` checks content against the row on the database it writes. Queries your policy makes are
routed as your router routes any other.

- **Write through `save_widget`, and change the scope through `change_widget_scope`.** A plain
  `save()` checks the content too, but it cannot ask the policy, so it stores a shared snapshot,
  and `save(update_fields=["scope"])` shares a widget the policy refuses or whose buttons would
  stop working. `QuerySet.update` and `bulk_create` check nothing.
- **Never send one person's saved data to another.** `operations` holds the values as the
  saver saw them. For any other viewer of a live widget, first empty the recipe's paths, then
  fill them with what that viewer's refresh answered.
- **The title is shown to every viewer**, and nothing checks it.
- **`recipe` holds the saver's call arguments and expressions.** Do not return it to anyone
  else.
- **Object keys and list lengths outside a bound value reach every viewer** as the saver
  saw them.
- **`visible` must show a personal widget only to its owner.** Pin only a widget that
  `visible` returns.
- **An `InvalidWidgetError` message may name a key of the data.** Show it only to the person
  saving. Its [`code`](#why-a-scope-was-refused) names no data, so a client can word that instead.
- **Text inside a component is not data.** The check covers the surface's data, not a label
  the model wrote straight into a component. Such a text reaches every viewer of a shared
  widget, so have the agent draw what came from a tool through the data.
- **A live widget writes its data once, at the root**, as `render_a2ui` does. Operations that
  patch the data afterwards are refused.
- **A recipe this release cannot read** raises `RecipeError` from `get_recipe()`. The widget
  still loads and can be renamed with `save(update_fields=["title"])`. Compile its recipe
  again to refresh it.

### Sharing it later, and taking it back

A person may try a widget on their own first, and share it once it is right. `change_widget_scope`
changes the scope of the saved row, and nothing else:

```python
from django_spec_agents import AgentDeps
from django_spec_agents.widgets.change_widget_scope import change_widget_scope


async def share(request, widget, *, toolsets):
    return await change_widget_scope(
        AppWidgetPolicy(),
        request,
        widget,
        WidgetScope.SHARED,  # or WidgetScope.PERSONAL to take it back
        toolsets=toolsets,  # built for the person who shares
        deps=AgentDeps(user=request.user),
    )
```

The widget keeps its id, every viewer's pin, `saved_by`, `saved_at` and `version`: the content
did not change, and the scope is read again at every refresh and click. Asking for the scope it
already has changes nothing and gives the same answer. The row is locked, on the database it is
written to, while it is judged and written, so of two requests at once the last one wins, and one that comes after a delete raises
the model's `DoesNotExist`.

| | Sharing asks | Taking it back asks |
| --- | --- | --- |
| `can_write` | of the stored row and of the result | of the stored, shared row alone |
| `allows_shared_snapshot` | of a snapshot | nothing |
| `keeps_viewer` | nothing | of the result |
| the content | no frozen path, and every button reachable and listed | what any save of the scope checks |

`WidgetWriteRefusedError` says that `can_write` or the snapshot rule refused. `InvalidWidgetError`,
with field `scope`, names what stops it, and its `code` says which it was:

- **A frozen path**, `frozen_path`. A shared live widget cannot freeze one, and compiling again
  cannot help, since the row keeps no chat to compile from.
- **A button that would stop working**, `unavailable_button`. Each button's tool is looked up in
  `toolsets`, as a click would, and none is called. A tool the sharer cannot reach refuses too, and
  so does a fixed value the schema does not list. Saving it again as shared, from the chat, may
  bind the button another way.
- **A widget nobody would see**, `no_viewer`. Once it is personal, `visible` decides who sees
  it, the saver in one app and the owner in another. A widget whose saver's account is gone may be
  seen by nobody, who then cannot delete it either. Override `keeps_viewer` to refuse it, and the
  message says to delete the widget instead. The package decides nothing on `saved_by`; your policy
  does.

A shared widget is **listed, not pinned**, for its viewers: each pins it for themselves. A home
page that lists only pinned widgets does not show it until they do. Taking it back leaves the
other viewers' pins in the table, unshown, and they come back if it is shared again.

!!! warning "The viewers may be on another mount"
    A shared widget is usually seen where it was not designed. There, the mount must offer the same
    toolset ids and tools, name the same read-only tools, and serve the same A2UI catalog.
    Otherwise a button is `unavailable` and a refresh fails. A widget fed by tools that ask for an
    admin's permissions refreshes for nobody else.

Nothing makes a person review the recipe before it is shared, and the sharer never sees it, so
let the question you ask before sharing say who will see it and that the title and labels reach
everyone as written.

#### Why a scope was refused

`InvalidWidgetError.code` is for a client that words the refusal itself, in its reader's language.
The list is closed:

| `code` | Raised by | What the person can do |
| --- | --- | --- |
| `frozen_path` | saving as shared, and sharing later | keep it personal, or ask for a widget that freezes nothing |
| `unavailable_button` | sharing later | save it again as shared, from the chat |
| `no_viewer` | taking it back | leave it shared, or delete it |

`code` is `None` for every other `InvalidWidgetError`, whose `field` still names the part at fault.

### Who manages a widget

A widget your company made for its customers can say so. Answer `managed` with a `Managed`, whose
`by` is the name to show, as in "Managed by Northwind":

```python
from django.conf import settings

from django_spec_agents import Managed


class AppWidgetPolicy(WidgetPolicy[Widget]):
    ...

    def managed(self, request, row):
        return Managed(by="Northwind") if row.owner_id == settings.TEMPLATE_OWNER_ID else None
```

It is a label and locks nothing. `can_write` decides every save and change of scope, so refuse the
edit there too if the person may not change the widget. Nothing in this package reads the label. A
transport reads it with `who_manages(policy, request, widget)`, which answers `None` for an
ordinary widget.

A `Managed` may also hold a `reason`, a `link` and your own `custom` keys.
[Skills have the same hook](skills.md#saying-who-manages-a-skill), and that section describes them
and says what `who_manages` checks of the link. Write `managed` as a sync method: an async one is
not awaited, so every widget is an ordinary one, and an error is logged.

## Refreshing

A refresh replays the widget's calls as the viewer and puts each answer at the place in
the saved data it belongs to:

```python
from django_spec_agents import AgentDeps
from django_spec_agents.widgets.apply_path_outcomes import apply_path_outcomes
from django_spec_agents.widgets.replay_tool_call import replay_tool_call
from django_spec_agents.widgets.types.replay_call import ReplayCall
from django_spec_agents.widgets.types.replay_mode import ReplayMode


async def refresh(saved_data, calls, *, viewer, toolsets, audit_logger, guard):
    outcomes = {
        pointer: await replay_tool_call(
            toolsets,  # built for this viewer
            call,
            AgentDeps(user=viewer),
            mode=ReplayMode.REFRESH,
            audit_logger=audit_logger,
            guard=guard,  # the ToolGuard the agent's runs use
        )
        for pointer, call in calls.items()
    }
    return apply_path_outcomes(saved_data, outcomes)


calls = {"/orders": ReplayCall("specs", "list_orders", {"limit": 20})}
```

A key of `calls` is a JSON Pointer into the widget's data. `apply_path_outcomes` fills a
path whose call answered and empties every other one: it removes an object's key, or sets
an array's item to `None` so the other items keep their places. Never show such a path's
saved value instead: it may hold what another user could read.

For the same reason, whatever the widget's data holds under **no** pointer is shown to
every viewer as the saver saw it. `AbstractWidget` refuses to save a live widget with such a
value. If you store widgets another way, `uncovered_pointers(data, pointers)` lists them.

## Replaying one call

`replay_tool_call` makes one saved call with the viewer's own permissions, unless a capability's
wrapper hands the tool another user, and no model.
The toolset is found by its id among those you pass, with every wrapper around it, such as
a filter, a prefix or an approval, still in force.

| Mode | Runs |
| --- | --- |
| `ReplayMode.REFRESH` | a tool that declares `readOnlyHint` or that `read_only_tools` names, and only when a run would not ask a person first |
| `ReplayMode.ACTION` | the same, and any other tool with `consent=True`: a person agreed to this call |

The `ReplayResult` holds a value only when its status is `ok`:

| Status | Meaning |
| --- | --- |
| `ok` | the tool answered |
| `refused` | this viewer may not call it, never connected its connector, the mode does not allow it, or [a capability's hook](#the-hooks-of-a-capability) hides or stops it |
| `unavailable` | the tool or its toolset is gone, several toolsets share the id, or a capability given as a function brings the tool |
| `failed` | the call itself failed, or its server did not answer |
| `client` | the browser runs this tool; nothing ran here |

The result never says why. The reason is on the call's `AuditEvent`, recorded with
`started_by="widget"`.

- **Build the toolsets for the viewer.** The `[mcp]` bridge acts as the user of the
  request it was built with, not as `deps.user`.
- **Pass the guard**, or the agent's capabilities where they include it. Without either, the tools
  your `ToolGuardConfig` and registry mark for approval are not held. With both, the stricter
  answer counts.
- **Give a dynamic toolset an `id`**, since a call is matched by id.
- **Pass the agent's capabilities**, also where none of them brings the tool. Without them their
  hooks do not run, and nothing says so.
- **A connector's tool refreshes only where the viewer always allows it.** A viewer who
  cannot write a shared connector cannot always allow its tools, so a refresh is refused.
- A row the viewer's scope hides is not found rather than denied, so it is `failed`. So is
  a connector that answers a bare HTTP 401 or 403, which the MCP client does not report.
- A denial your `exception_map` turns into a payload is an answer, so it is `ok`.

### Tools that a capability brings

`agent.toolsets` includes the toolsets of the agent's capabilities. Those list their tools only
where the call names the capability they belong to, so pass the agent's root capability with them:

```python
from django_spec_agents import AgentDeps
from django_spec_agents.widgets.replay_tool_call import replay_tool_call
from django_spec_agents.widgets.types.replay_mode import ReplayMode


async def replay(agent, call, *, viewer, guard, audit_logger):
    return await replay_tool_call(
        agent.toolsets,
        call,
        AgentDeps(user=viewer),
        capabilities=[agent.root_capability],
        mode=ReplayMode.REFRESH,
        guard=guard,
        audit_logger=audit_logger,
    )
```

`run_widget_action`, `compile_recipe` and `bind_actions` take the same `capabilities`. With them
the capabilities' tools are found and [their hooks](#the-hooks-of-a-capability) run. A write still
needs a person's consent, and the guard still holds what it held.

- **Pass the root rather than a list of your own.** It holds every capability the agent has. One
  you leave out can fail the tools of the others, and its hooks do not run.
- **A deferred capability counts as loaded**, since there is no model to load it. Its tools are
  found and its hooks run.
- **A capability given as a function never runs here**, since it exists only inside a run. A
  replay or a click that needs its tool is `unavailable`, and the audit line says why. A compile
  freezes the paths that read it, a bind leaves the button unbound, and the agent's other tools
  work as before.

### The hooks of a capability

Three hooks of the capabilities you pass run here, in the order a run uses:

| Hook | Runs on | What it can do |
| --- | --- | --- |
| `prepare_tools` | a refresh, a click, and a save (`compile_recipe` and `bind_actions`) | hide a tool: a refresh and a click answer `refused`, the click before any card, and a save does not bind it |
| `get_wrapper_toolset` | a refresh, a click and a save. A save makes no call, so only what the wrapper does to the list of tools counts there | hide a tool, as above. On a call it can also stop the call, or change its arguments or its answer |
| `before_tool_execute` | a refresh, and a click once it is agreed to | stop the call, or change its arguments. It does not run on a save |

!!! warning "No other hook runs"
    The hooks around validation, `wrap_tool_execute`, `after_tool_execute`,
    `on_tool_execute_error` and the hooks of a run or a model request are never called. Put a rule
    that must hold here in one of the three above, or in the tool or the toolset itself. A
    capability given as a function gets no hook at all, so a rule it adds does not hold here.
    So of `ToolGuardrail`, its `guard` holds on a refresh and a click, and its `result_guard` never
    runs.

**A hook can refuse a tool and never permit one.** The tool's own definition, the one
`prepare_tools` leaves and the one the wrappers leave must all pass each check: whether it only
reads, whether it asks a person, whether the browser runs it, and whether its schema fits the
button. So `SetToolMetadata` adding a `readOnlyHint` does not make a tool refresh. The tool then
runs as its toolset defines it.

What a hook or a wrapper says about a tool never permits it. Whom the tool runs for is the
wrapper's choice, as in a chat, so a wrapper must not hand it a user with more rights than the
viewer.

These checks hold for calls that go through the toolset the wrapper was given. They cannot see a
wrapper that takes the innermost toolset out of it, with `toolset.apply(...)`, and calls a tool on
that directly. Such a call runs, a write on a refresh included, even where the answer is
`refused`. Nor can they see one that edits the host's own tools in place, which changes them for
every later call and run as well. Call the toolset you were given, and leave its tools as they are.

What a call gets from `before_tool_execute`:

| The hook | The call |
| --- | --- |
| returns changed arguments | runs with them, and the audit line shows them. The consent card showed the old ones |
| raises `ApprovalRequired`, a denial such as `PermissionDenied`, or `SkipToolExecution` | `refused`. The result in a `SkipToolExecution` is not used: it is usually the reason for the model |
| raises `ModelRetry`, `CallDeferred` or anything else | `failed` |

The tool does not run in the last two rows. A hook that fails while the tools are listed is also
`failed`, and a save binds none of that toolset's tools.

What a call gets from the toolset that `get_wrapper_toolset` returns:

| The wrapper | The call |
| --- | --- |
| hides the tool, or never asks the toolset for its tools | `refused` |
| asks for approval, as `approval_required` does | a refresh is `refused`, and a click a person agreed to runs |
| approves the call itself | still `refused` where the tool's own toolset asks a person and nobody agreed |
| changes the arguments | runs with the changed ones. The audit line and the consent card show the ones from before |
| changes the answer | `ok`, with the changed answer |
| answers without calling the tool | `refused`, since such an answer is usually the reason for the model |
| calls another tool in its place | `refused`, and the other tool does not run |
| turns the tool's error into an answer, or into another error | `refused` for a denial and `failed` for the rest, as without the wrapper |
| raises, or needs a run or a model | as for `before_tool_execute` above |
| replaces the toolset inside it, as `toolset.visit_and_replace(...)` does | `refused` for every tool of it, a harmless filter applied that way too. Wrap the toolset instead, as `toolset.filtered(...)` does |
| swallows an error of the toolset's tool listing and lists nothing | `failed`, and a save binds none of its tools. A wrapper that lists again and succeeds works |
| hands the tool another user, with `replace(ctx, deps=other)` | the tool runs for that user, and refuses one with fewer rights |
| replaces `annotations`, as `SetToolMetadata(annotations={"title": "Total"})` does | a read that lost its `readOnlyHint` is `refused`, unless you name the tool in `read_only_tools` |

#### Wrappers that stay out

Some wrappers only change how a model reaches a tool, or how a run carries out the call. There is no
model and no run here, so these are left out, and their capabilities do not stop a call:

| Left out | Because its wrapper |
| --- | --- |
| `ToolSearch`, and the loader of deferred capabilities that pydantic-ai adds | offers tools step by step, as the model asks for them |
| `CodeMode`, `IPythonCodeMode`, `ToolBridge` | puts the tools behind one that the model calls. No sandbox and no kernel starts here |
| `BackgroundTools` | adds a `run_in_background` argument for the model. The tool runs within the call here |
| `ReportToolErrors` | words an error for the model |
| the durable engines, such as `TemporalDurability` and `DBOSDurability` | runs the call as a step of a workflow. The tool is called directly here |

A subclass stays out as well, unless it has a `get_wrapper_toolset` of its own. The other hooks of
these capabilities still run.

!!! warning "Any other wrapper that hides a tool refuses it"
    A tool hidden by a rule looks the same as one moved behind another tool, so a code mode of your
    own refuses every tool it hides, and a save binds none of them. To keep those tools in saved
    widgets, have the wrapper's `get_tools` return the tools as it got them where `ctx.run_id`
    starts with `widget-`. Its `call_tool` must then pass such a call on.

**What a hook finds where there is no run:**

- **The viewer**, in `ctx.deps`.
- **The call**, in `before_tool_execute` and in a wrapper's `call_tool`: `ctx.tool_name`,
  `ctx.tool_call_id` and `ctx.tool_call_approved`. The last is `True` where a person agreed or the
  button runs on one click, so a hook that asks for approval should let such a call pass.
- **A `run_id` that starts with `widget-`**, new for each call. No run has it.
- **No run.** `ctx.messages` is empty, and `ctx.agent` and `ctx.conversation_id` are `None`. A hook
  that fails without them fails the call.
- **No model.** A request to `ctx.model` raises, so the call is `failed`. A hook with a model of its
  own asks it on every refresh, for every viewer, and pays for it.

How this differs from a run:

- **Each call starts from fresh state**: `for_run` is called for each one, and a `CapabilityState`,
  which pydantic-ai keeps on the run from 2.83, starts empty. A hook that counts calls starts at
  zero every time, so a limit for a run, such as that of `ToolBudgets`, does not limit refreshes. A
  save starts afresh for each toolset it lists.
- **A hook sees one toolset at a time**, the one with the tool, under the names the tools have now.
  One that decides on a tool because another is there may decide otherwise here.
- **A wrapper that renames a tool hides it.** A tool is found by the name its own toolset gives it.
- **A save does not see a rule that holds only the call.** A read that a wrapper's `call_tool`
  holds can still be saved, and each refresh then answers `refused`. Hide the tool as well to keep
  it out of a save.
- **A hook that begins something is never told that it ended.** `StepPersistence` notes a replayed
  call as started and never as completed, so its store grows with each refresh.
- **`AuditCapability` writes nothing here.** `replay_tool_call` writes the call's one line to the
  `audit_logger` you pass.
- As on a run, a `prepare_tools` that adds or renames a tool is an error.

## Buttons

In a chat, a button names no tool. It sends a name the model made up, such as `mark_paid`, with
a few values, and the model then picks the tool. A saved widget has no model to ask, so
`widget.actions` records the choice, by the name the button sends:

```json
{
  "mark_paid": {
    "tool": "set_invoice_status",
    "toolset": "specs",
    "fixed": {"status": "paid"},
    "context": {"invoice": "/invoice"}
  }
}
```

| Field | Holds |
| --- | --- |
| `tool`, `toolset` | the tool to call, and the id of the toolset that has it |
| `fixed` | arguments with the same value at every click |
| `context` | arguments taken from the click: each a JSON Pointer into the values the button sends |

A button with no binding does nothing. A snapshot takes no bindings, and neither does a name
that no component sends, or a key that one of the components sending it leaves out: saving
either raises `InvalidWidgetError`.

### Binding the buttons

Where you know the buttons' names, because your prompt or catalog fixes them, write the bindings
yourself:

```python
from django_spec_agents.widgets.actions.types.action_binding import ActionBinding

actions = {
    "mark_paid": ActionBinding(
        tool="set_invoice_status",
        toolset="specs",
        fixed={"status": "paid"},
        context={"invoice": "/invoice"},
    )
}
```

For names nobody foresaw, `bind_actions` asks a model, once, when the widget is saved. Run it
beside `compile_recipe`, so that both fit the time a person waits:

```python
import asyncio

from django_spec_agents import AgentDeps
from django_spec_agents.widgets.actions.bind_actions import bind_actions


async def compile_and_bind(compiling, operations, scope, *, saver, toolsets, audit_logger):
    compiled, bound = await asyncio.gather(
        compiling,  # the `compile_recipe` call
        bind_actions(
            operations,
            action_tools=["set_invoice_status", "send_reminder"],
            scope=scope,
            model="anthropic:claude-sonnet-5-5",
            toolsets=toolsets,  # built for the person who saves
            deps=AgentDeps(user=saver),
            audit_logger=audit_logger,
        ),
    )
    return compiled.recipe, bound.actions  # `WidgetDraft` takes both
```

!!! warning "The model can pick the wrong tool"
    Nothing can prove that the tool is the right one. The model may bind an "Archive" button to
    `delete_invoice`, if you list both. What catches it is the consent card, which shows the tool
    and its arguments before anything runs. So list only tools you would let any button call, and
    have the card show everything it is given.

- **`action_tools` is your list**, and only its tools can be bound. One that only reads is left
  out, since a click shows no answer, and so is one the browser runs.
- **The model sees the surface's components and the listed tools' schemas**, and not the chat,
  a tool's result or the widget's data. A text the agent wrote straight into a component is part
  of the component.
- **The server checks each proposal.** The saver has the tool, every required argument is filled,
  no argument is unknown, and every component that sends the name has each key. What fails stays
  unbound, and `bound.unbound` names it, so you can tell the person.
- **A failure never raises.** `bound.status` is `complete`, `nothing_to_bind`, `timed_out` or
  `model_failed`. One `AuditEvent` named `widget.bind_actions` records the cost.

### Sharing a widget with buttons

A fixed value is the saver's, and the card shows it to every viewer. So a shared widget may fix
only a value that the tool's schema lists: one of an enum, a constant, or true or false.
`bind_actions` leaves any other button unbound, and `change_widget_scope` refuses to share a widget
with such a button. `run_widget_action` checks again at each click, which covers bindings you wrote,
a tool whose schema changed since, and a widget shared another way: such a button is `unavailable`.
A personal widget may fix any value.

### Taking a click

```python
from django_spec_agents import AgentDeps
from django_spec_agents.widgets.actions.run_widget_action import run_widget_action


async def click(widget, name, context, consent, *, viewer, toolsets, audit_logger):
    result = await run_widget_action(
        widget,  # one that the policy's `visible` returned
        name,
        context,
        consent=consent,  # the token the browser sent back, or None
        toolsets=toolsets,  # built for this viewer
        deps=AgentDeps(user=viewer),
        audit_logger=audit_logger,
    )
    return result.status, result.consent
```

**Every click asks, unless [you say it need not](#one-click).** The first call runs nothing. It
answers `consent` with a card: the tool, its arguments, a `prompt` where there is one, and a
`token`. Show the card. If the person agrees, send the same click with the token, and the tool
runs. If anything the card showed has changed since, the token no longer matches, and the answer is
a new card.

| Status | Meaning |
| --- | --- |
| `ok` | the tool ran: refresh the widget |
| `consent` | nothing ran: show `result.consent` |
| `refused` | this viewer may not call the tool, never connected its connector, or [a capability's hook](#the-hooks-of-a-capability) hides or stops it |
| `unavailable` | the button is bound to nothing, its tool is gone or changed or comes from a capability given as a function, its schema cannot be read, or a shared widget fixes a value the schema does not list |
| `failed` | the click lacks a value the tool needs, or the call itself failed |

- **The result never holds the tool's answer.** It was written for a model, and may say more than
  the widget shows. Refresh the widget instead.
- **A token works more than once.** It names one exact call and is no secret. Sent twice, the tool
  runs twice, so disable the button while a click is in flight, and keep the route's CSRF
  protection.
- **`prompts` holds your own question for a tool**, by the tool's name, the one it has now or
  the one it was bound under. Without one, the card has the tool's `x-confirm` text. A tool that
  raises its own approval gets this card, not its own, and with `one_click` it gets none.
- **Only the bound keys of `context` are read.** A tool, an argument or any other key the client
  adds is ignored.
- **A number typed into a text field** arrives as text. It becomes a number where the argument
  takes a number and no text. The tool checks every other type after the person agreed, and then
  answers `failed` with nothing run.
- **The toolsets are opened twice for a click that runs**, once for the card and once for the
  call. For a connector that is two sessions.

#### One click

A person who works through a queue presses twice for each item, once on the button and once on the
card. Pass `one_click=True` to `run_widget_action`, and the first call runs the tool and answers
`ok`. The default, `False`, still asks.

!!! warning "Nobody sees the arguments before the tool runs"
    The card is what catches a wrong tool or a changed amount. Without it, send the amount or the
    version the person saw as an argument, and have the tool refuse when it has changed since.

- **Set it only for a binding your own code wrote**, never for one a model proposed, such as
  `bind_actions` does. Check that `widget.actions[name]` still holds your binding: a model may
  have proposed another one under the same name.
- **Decide it at each click, and do not store it with the widget.** Then you can withdraw it, and it
  stops for every widget already saved.
- **Only the question goes.** The binding, the arguments, the rule for a shared widget, the
  viewer's own permissions and the capabilities' hooks are checked as before. The result can be
  any status but `consent`.
- **A tool that raises its own approval counts as approved**, by your choice. That includes a
  connector's tool that the viewer never set to "always allow", the one case where
  [nobody sees a connector call's arguments first](connectors.md#approval-on-every-call). The viewer must
  still have connected the connector and be allowed to call the tool.
- **The audit line says that nobody was asked**, with `answered_by="host"`. It is `None` where the
  person agreed on a card, and where a check stopped the click before the call.
- **A repeated post runs the tool twice**, so disable the button while a click is in flight.

To show which buttons work, compare `surface_actions(widget.operations)`, the names the buttons
send, with `widget.actions`.

## Recipes

A model seldom shows a tool's answer as it came. It sums, filters, takes the top five or
joins two calls. A **recipe** records how: the calls to make again, and for each place in
the widget's data an expression that computes it from their answers. A refresh runs the
recipe with no model.

```json
{
  "format": "widget-recipe",
  "version": 1,
  "language": "jsonata-2",
  "timezone": "Europe/London",
  "parameters": {"since": {"kind": "month_start"}},
  "calls": [
    {
      "id": "users",
      "tool": "query_model",
      "toolset": "admin",
      "side": "server",
      "arguments": {"model": "user", "filter": {"date_joined__gte": "2026-12-01"}},
      "argumentParameters": {"/filter/date_joined__gte": "since"}
    }
  ],
  "paths": {
    "/newUsers": {"calls": ["users"], "expr": "$count(calls.users)"}
  },
  "frozen": ["/title"]
}
```

| Field | Holds |
| --- | --- |
| `timezone` | the zone every parameter is dated in, so each viewer sees the same window |
| `parameters` | values computed at each refresh: `today`, `now`, `week_start`, `week_end`, `month_start`, `month_end`, or `days_ago` with `n` |
| `calls` | at most 50 tool calls, and 8 unless you raised [`call_limit`](#how-many-calls-a-widget-may-make); `argumentParameters` puts a parameter at a JSON Pointer inside the arguments; `side` is `server`, or `client` for a tool the browser runs |
| `paths` | at most 32 JSON Pointers into the widget's data, each with the calls it reads and its expression, at most 4,096 characters |
| `frozen` | pointers that keep the value saved with the widget |

`parse_recipe` reads a stored document and raises `RecipeError`: with the code
`unsupported` for another format, version or language, and `invalid` for a broken recipe.
A recipe is never migrated, so compile the widget's recipe again instead. `dump_recipe`
writes the document back, and `recipe_schema` is its JSON Schema.

### Evaluating a recipe

```python
import asyncio

from django.utils import timezone
from django_spec_agents.widgets.apply_path_outcomes import apply_path_outcomes
from django_spec_agents.widgets.recipe import RecipeEvaluator, parse_recipe, resolve_arguments
from django_spec_agents.widgets.types.replay_call import ReplayCall
from django_spec_agents.widgets.types.replay_status import ReplayStatus

EVALUATOR = RecipeEvaluator()  # one for the process


async def refresh(saved_data, document, replay):
    recipe, at = parse_recipe(document), timezone.now()
    arguments = resolve_arguments(recipe, at=at)
    results = {}
    for call in recipe.calls:
        replayed = await replay(ReplayCall(call.toolset, call.tool, arguments[call.id], call.side))
        if replayed.status is ReplayStatus.OK:
            results[call.id] = replayed.value
    outcomes = await asyncio.to_thread(EVALUATOR.evaluate, recipe, results, at=at)
    return apply_path_outcomes(
        saved_data, {pointer: outcome.result for pointer, outcome in outcomes.items()}
    )
```

`replay` is `replay_tool_call` with your viewer's toolsets and deps, as above. A call with
`side="client"` is not run here: `replay` answers `client`. The browser runs it and posts the
result back, and you put that result in `results` under the call's id. Take `at`
once, so that the arguments and the expressions agree on what today is. When you check a
new recipe against the data it was written from, pass the time that data was made.

An expression is [JSONata](https://docs.jsonata.org/) 2. It reads the answers as
`calls.<id>` and the parameters as `$params.<name>`, and it sees only the calls its path
names. `$random`, `$shuffle` and `$eval` are refused wherever they appear, because their
answer cannot be computed again.

`$now()` and `$millis()` answer `at`, not the clock, so a recipe evaluated twice at one
instant answers the same. `$now()` is in UTC. For the viewer's day use a parameter, which
is dated in the recipe's timezone: late in the evening, the two can differ by a day.

A path that fails does not stop the others. Its `PathOutcome` has an `error` in place of
a `value`, and its `result` is what `apply_path_outcomes` takes. The error's `code` says
why. Its message may quote data, so log it and never show it to a viewer.

### The limits

Expressions are written by a model, and a short one can ask for gigabytes or for hours.
So `RecipeEvaluator` never evaluates in your process. Each `evaluate` starts one child
process for all of the recipe's paths, and the operating system holds it to its limits:

| Limit | Value | A path over it |
| --- | --- | --- |
| address space of the child | 256 MB | `out_of_memory` |
| CPU time of the child | 2 s | `timeout` |
| the whole of `evaluate` | 5 s (`timeout`) | `timeout` |
| results passed in, together as JSON | 1 MB | `results_too_large`, every path |
| one path's answer as JSON | 64 KB | `output_too_large` |
| one path's answer, lists and objects inside each other | 64 levels | `too_deep` |
| children at once | 2 (`max_children`) | waits, then `unavailable` |

Each answer is written as its path finishes. An expression that makes the system end the
child therefore costs only its own path and those after it, which answer `not_run`.

The 2 s cover the whole recipe, not one path. That is ample for sums and filters. But 32
paths that each call a function on every one of 10,000 rows can run out: do the work once,
in a tool, and let the recipe pick from its answer.

A stored recipe holds at most 50 calls (`MAX_CALL_LIMIT`), and no setting changes that. Fifty
calls share the limits above: 1 MB for all the results together, so about 20 KB for each call,
64 KB for one answer, and 5 s. The calls themselves are made before `evaluate`, outside its 5 s.
How many calls a new recipe may have is the `call_limit` of
[`compile_recipe`](#how-many-calls-a-widget-may-make).

The child has an empty environment and no access to your settings. Where it cannot start,
every path answers `unavailable`, and nothing is evaluated in your process instead.

- **Share one evaluator.** The cap on children belongs to the instance, so build one for
  the process and not one for each request.
- **The calling thread waits.** An async caller uses a thread, as above. A gunicorn `sync`
  worker serves no other request until the child is done.
- **Pass `interpreter` where `sys.executable` is not Python**, as may happen when a server
  embeds it. It is the path of a Python that has this package's dependencies.

| Where | State |
| --- | --- |
| Linux | supported: CI tests the limits on x86-64, and they were tried on arm64 |
| gunicorn (`sync`, `gthread`, `gevent`) and uvicorn on Linux | tried: each can start the child |
| macOS | for development only: it has no memory limit, so a hostile expression can take gigabytes until the CPU limit ends it |
| Windows | unsupported |
| an x86-64 container emulated on Apple silicon | the child cannot start under the memory limit, so every path answers `unavailable`; use an arm64 image |
| uWSGI, mod_wsgi, Daphne, Hypercorn, a seccomp profile stricter than Docker's, serverless hosts | untested |

### Checking a new recipe

A recipe that gives the right answer today can still break tomorrow. JSONata answers a
single match bare rather than as a list of one, and drops a key whose value is nothing. So
check a recipe twice before you store it:

```python
from django_spec_agents.widgets.recipe import probe_shape, same_value


def check(evaluator, recipe, results, saved, rendered_at):
    outcomes = evaluator.evaluate(recipe, results, at=rendered_at)
    wrong = [p for p, outcome in outcomes.items() if not same_value(outcome.value, saved[p])]
    issues = probe_shape(evaluator, recipe, results, saved, at=rendered_at)
    return wrong, issues
```

`saved` is the value at each path as the model drew it, by pointer. `same_value` compares
two JSON values: `8` is `8.0`, and `true` is not `1`. An outcome with an error has no
value, so check its `error` too where `None` was saved.

`probe_shape` runs the recipe again on the same results with no rows, with each row alone
(eight at most) and with the rows doubled. It returns a `ShapeIssue` for each path whose
answer disappears, or whose lists, objects or keys differ from the saved ones. Each has a
one-line `message` for whoever writes the recipe, which quotes the data. A path
that ends its child is judged alone, and the others run again without it. All of this can
take many seconds, so do it when a widget is saved and never in a refresh.

Four things to know when you write a recipe:

- **Put a list around what you sum.** `$sum([rows.total])` is `0` for no rows, while
  `$sum(rows.total)` is nothing. `$max`, `$min` and `$average` are nothing either way.
- **Write rows, not an object keyed by the data.** `{"2": 12, "3": 12}` has other keys on
  other data, so the probe refuses it.
- **It misses a list joined into a text**: `'Open: ' & rows[done].title` reads `Open: a`
  for one row and `Open: ["a","c"]` for two. Use `$join([rows[done].title], ', ')`.
- **It misses a group in the middle of a path**, as in `[rows{room: $count($)}.A]`. Group
  last, or put the group in brackets of its own.

## Compiling a recipe

`compile_recipe` writes the recipe when a person saves a widget live. It reads the chat,
asks a model for the expressions and proves each one before it counts.

```python
from django_spec_agents import AgentDeps
from django_spec_agents.widgets.compiler import compile_recipe
from django_spec_agents.widgets.recipe import RecipeEvaluator

EVALUATOR = RecipeEvaluator()  # one for the process


async def save(
    messages, render_call_id, data, *, saver, toolsets, guard, audit_logger, browser_zone
):
    compiled = await compile_recipe(
        messages,  # the chat, as pydantic-ai messages
        render_call_id,  # the id of the tool call that drew the widget
        data,
        model="anthropic:claude-sonnet-5-5",
        evaluator=EVALUATOR,
        timezone=browser_zone,
        toolsets=toolsets,  # built for the person who saves
        deps=AgentDeps(user=saver),
        guard=guard,
        audit_logger=audit_logger,
    )
    if not compiled.is_live:
        ...  # nothing refreshes: say so, with compiled.status
    return compiled.recipe
```

It works in four steps:

1. **It picks the calls.** Every call that succeeded in the turn that drew the widget, and
   calls of the two turns before it whose results show in the data: 20 calls, or `call_limit`
   if that is more, and 200 KB at most, the nearest first. A call to a tool that a refresh
   would refuse is left out. Tool names must match exactly, so a connector renamed since the chat
   is left out. `client_tools` names the tools of the browser that may run in a refresh.
2. **The model writes a draft.** It names calls by a short id and never a tool or an
   argument, so a tool result with instructions in it cannot add a call to the recipe.
3. **The server runs the draft** on the results the chat stored, at the time of the chat. A
   path must give the saved value again and pass `probe_shape`. If one does not, the model
   reads where the answer differs and tries again, three drafts at most.
4. **What is proven is bound, and the rest is frozen.** `compiled.recipe` is ready for
   `dump_recipe`.

Each path also runs with every call null and with every list emptied, and one that fails on null
runs with every text and number blanked too. The path is refused if all its answers still hold a
value of the chat, since it would show one person's values to everyone:

- a text of the results, alone or inside a longer one, as in `'Blue Harbour: ' & $sum(...)`
- a number of the results inside a text, as in `'41 invoices are late'`
- a number other than 0 that the widget shows

So a fixed label that names a value of the results stays frozen. So does a path whose pointer
names a key that holds one, such as `/by/Blue Harbour`. Write rows instead of such keys.

This catches copies, but it cannot prove there are none, so review a recipe before it is shared.
These get through:

- A constant behind a condition, as in `$count(calls.c1) > 0 ? 46 : 0`.
- A value that looks like a field name, when it is a key or part of a longer text. `open` is
  often a row's value and a word of a label, and a username such as `jsmith` looks the same.
- A text of one or two characters, a part of a text such as `Blue`, and inside a text a whole
  number under 10 or a total that no result holds.

| `status` | Why paths are frozen |
| --- | --- |
| `complete` | the model left them out, as it should a title |
| `drafts_spent` | the third draft still failed somewhere |
| `timed_out` | the time ran out |
| `model_failed` | the model could not be built, or its provider failed |
| `unavailable` | no child process could start, or none was free in time |
| `no_calls` | no call to refresh, or no data; no model was asked |

A path proven in any draft stays bound, whatever the status, unless a later one overlaps it,
the recipe is full, or the two drafts give one parameter or argument different meanings.

- **The time limit covers everything**: the toolsets, the model, the tries and the probe have
  60 seconds together (`timeout`). When it passes, `compile_recipe` returns at once. One
  evaluation may still run in its thread, for 5 seconds at most.
- **Keep the messages' timestamps.** "This month" becomes a parameter only where the argument
  in the chat holds exactly what the parameter was then. A message stored with no time reads
  as now, so the time of the widget counts only where the request before it has one too.
  Messages rebuilt from what a browser sent have none, and then every argument stays as it is.
- **It costs up to three model requests.** `compiled.drafts`, `input_tokens` and
  `output_tokens` say how much. One `AuditEvent` named `widget.compile` records them with how
  many paths are bound and frozen, not which, and holds no data.
- **A failure of the model never raises.** The log names the error and where it was raised,
  but not its message, which may quote the chat. An unknown `timezone` raises `ValueError`.

### Sums, averages and sorts

An amount sent as `$12,345.67` cannot be added, and dates sent as `01 Feb 2026` sort in the wrong
order with no error. Have the chat ask for the values without formatting: a tool whose formatter
[opted in](spec-tools/quickstart.md#raw-values-to-compute-from) takes `raw_values`, and the model
is told to send `true` before it draws a widget. The argument is part of the recipe's call, so every
refresh asks for the same values:

```json
{
  "calls": [
    {
      "id": "c1",
      "tool": "invoices",
      "toolset": "spec-tools",
      "side": "server",
      "arguments": {"raw_values": true}
    }
  ],
  "paths": {
    "/total": {"calls": ["c1"], "expr": "$sum([calls.c1.items.$number(amount)])"}
  }
}
```

- **A `Decimal` arrives as a string**, such as `"12345.67"`, so the expression needs `$number`. The
  model that writes the recipe is told so.
- **An amount is never read out of formatted text.** The model is told to leave such a path out, and
  it stays frozen. An expression that strips `$` and `,` works until a value is written `-$50.00` or
  `($50.00)`.
- **The widget shows the raw value**, so format it there: give it the currency or the date format.
- **A widget saved from a formatted call stays as it was.** A compile cannot add `raw_values` to a
  call: ask in the chat again and save the new widget.
- **A saved raw widget fails if the tool stops offering `raw_values`.** Once no formatter on the
  tool has `raw_on_request`, a refresh sending `{"raw_values": true}` gets `ReplayStatus.FAILED`. Put
  `raw_on_request` back, or ask in the chat again and save a widget that no longer asks.

### How many calls a widget may make

A recipe makes at most 8 different calls by default (`DEFAULT_CALL_LIMIT`). A path that needs a
ninth is frozen, so a widget fed by more calls keeps part of its data as it was saved. Pass
`call_limit` to allow more, from 1 to 50 (`MAX_CALL_LIMIT`). Any other number raises `ValueError`.
Both names can be imported, so that a host can check its own setting at startup:

```python
from django_spec_agents.widgets.recipe.types.default_call_limit import DEFAULT_CALL_LIMIT
from django_spec_agents.widgets.recipe.types.max_call_limit import MAX_CALL_LIMIT


def checked_call_limit(limit: int = DEFAULT_CALL_LIMIT) -> int:
    if not 1 <= limit <= MAX_CALL_LIMIT:
        raise ValueError(f"The call limit must be from 1 to {MAX_CALL_LIMIT}.")
    return limit
```

Before you raise it:

- **Each refresh costs more, for each viewer.** django-ag-ui makes a widget's calls one after
  another, on every refresh and for every person who looks at it. Fifty calls of 50 ms each take
  over 2.5 seconds before anything is computed.
- **It does not let a widget look up each new row.** The calls are fixed when the widget is saved.
  A widget that made one call for each of 12 orders asks about the same 12 orders for ever, and a
  13th order gets no call. Give the model a tool that returns the list with its details instead:
  that is one call, and it follows the data.
- **200 KB of results still bounds a compile.** The model sees only the calls whose results fit in
  it together. With a limit of 50, all 50 fit only if their results average 4 KB or less. A call
  that does not fit cannot be in the recipe, and the paths that need it are frozen.
- **An older release cannot read the recipe.** Before 0.49.0, `parse_recipe` raises `invalid` for a
  recipe of more than 8 calls. Upgrade every process that refreshes widgets before you raise the
  limit, and expect those widgets to stop refreshing if you go back.

Lowering the limit changes new compiles only. A recipe saved under a higher one is still read, and
still makes all its calls, until the widget is saved again.
