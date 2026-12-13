# Saved widgets

A widget is a surface an agent drew: a card, a chart, a table. Its data came from tool
calls the model made. To show the same widget tomorrow, or to another person, the calls
run again with no model in the loop, each as the person who is looking.

This package holds the parts of that which need no database: making one saved call,
computing the widget's values from what the calls answered, and putting them into its
data. Storing a widget and its recipe, and serving a refresh, are the host's.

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
every viewer as the saver saw it. Before you share a widget, check that each value that
came from a tool call is under a pointer.

## Replaying one call

`replay_tool_call` makes one saved call with the viewer's own permissions and no model.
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
| `refused` | this viewer may not call it, never connected its connector, or the mode does not allow it |
| `unavailable` | the tool or its toolset is gone, or several toolsets share the id |
| `failed` | the call itself failed, or its server did not answer |
| `client` | the browser runs this tool; nothing ran here |

The result never says why. The reason is on the call's `AuditEvent`, recorded with
`started_by="widget"`.

- **Build the toolsets for the viewer.** The `[mcp]` bridge acts as the user of the
  request it was built with, not as `deps.user`.
- **Pass the guard.** Without it, the tools your `ToolGuardConfig` and registry mark for
  approval are not held.
- **Give a dynamic toolset an `id`**, since a call is matched by id.
- **A connector's tool refreshes only where the viewer always allows it.** A viewer who
  cannot write a shared connector cannot always allow its tools, so a refresh is refused.
- A row the viewer's scope hides is not found rather than denied, so it is `failed`. So is
  a connector that answers a bare HTTP 401 or 403, which the MCP client does not report.
- A denial your `exception_map` turns into a payload is an answer, so it is `ok`.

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
| `calls` | at most 8 tool calls; `argumentParameters` puts a parameter at a JSON Pointer inside the arguments; `side` is `server`, or `client` for a tool the browser runs |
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
        replayed = await replay(ReplayCall(call.toolset, call.tool, arguments[call.id]))
        if replayed.status is ReplayStatus.OK:
            results[call.id] = replayed.value
    outcomes = await asyncio.to_thread(EVALUATOR.evaluate, recipe, results, at=at)
    return apply_path_outcomes(
        saved_data, {pointer: outcome.result for pointer, outcome in outcomes.items()}
    )
```

`replay` is `replay_tool_call` with your viewer's toolsets and deps, as above. Take `at`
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

outcomes = EVALUATOR.evaluate(recipe, results, at=rendered_at)
wrong = [p for p, outcome in outcomes.items() if not same_value(outcome.value, saved[p])]
issues = probe_shape(EVALUATOR, recipe, results, saved, at=rendered_at)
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

Three things to know when you write a recipe:

- **Write rows, not an object keyed by the data.** `{"2": 12, "3": 12}` has other keys on
  other data, so the probe refuses it.
- **It misses a list joined into a text**: `'Open: ' & rows[done].title` reads `Open: a`
  for one row and `Open: ["a","c"]` for two. Use `$join([rows[done].title], ', ')`.
- **It misses a group in the middle of a path**, as in `[rows{room: $count($)}.A]`. Group
  last, or put the group in brackets of its own.
