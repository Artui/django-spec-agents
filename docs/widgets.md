# Saved widgets

A widget is a surface an agent drew: a card, a chart, a table. Its data came from tool
calls the model made, shaped by the model into what the surface shows. To show the same
widget tomorrow, the calls run again and the shaping is repeated, with no model in the
loop.

This package holds the parts of that which need no database. Storing a widget, compiling
its recipe and serving a refresh are the host's.

## The recipe

A recipe is a JSON document stored beside a widget. It lists the calls to replay and, for
each place in the widget's data, a [JSONata](https://docs.jsonata.org/) expression over
the calls' results:

```python
from django_spec_agents.widgets.recipe import parse_recipe

recipe = parse_recipe(
    {
        "format": "widget-recipe",
        "version": 1,
        "language": "jsonata-2/profile-1",
        "timezone": "Europe/Budapest",
        "parameters": {"from": {"kind": "week_start"}, "to": {"kind": "week_end"}},
        "calls": [
            {
                "id": "shifts",
                "tool": "list_shifts",
                "toolset": "specs",
                "side": "server",
                "arguments": {"from": "2026-12-07", "to": "2026-12-13", "limit": 100},
                "argumentParameters": {"/from": "from", "/to": "to"},
            }
        ],
        "paths": {
            "/people": {"calls": ["shifts"], "expr": "[$distinct(calls.shifts.items.person)]"},
            "/hours": {"calls": ["shifts"], "expr": "$sum([calls.shifts.items.hours])"},
        },
        "frozen": ["/title"],
    }
)
```

- **`paths`** maps a JSON pointer into the widget's data to the expression that fills it.
  An expression reads a result as `calls.<id>` and a parameter as `$params.<name>`.
- **`frozen`** lists the pointers no expression reproduces. They keep their saved value.
- **`argumentParameters`** maps a pointer into a call's arguments to the parameter that
  replaces the literal there, so "this week" means the week of the refresh.
- **`side`** says who runs the call: the server, or the browser, which posts its result.

`parse_recipe` raises a `RecipeError`. Its code is `unsupported` when the format, the
version or the language is not one this release evaluates, which saving the widget again
fixes, and `invalid` when the recipe breaks a rule of its own format. `recipe_schema`
gives the JSON Schema, and `dump_recipe` the document to store.

The server alone evaluates a recipe. `widgets.recipe` is the only part of the package that
imports the evaluator, `jsonata-python`, which raises the process's recursion limit to
10,000 when it is imported.

## Refreshing

A refresh dates the calls' arguments, replays the calls as the viewer, evaluates the
paths over what came back, and puts the answers into the saved data:

```python
import asyncio
import datetime

from django_spec_agents import AgentDeps
from django_spec_agents.widgets.recipe import (
    apply_path_outcomes,
    evaluate_recipe,
    resolve_arguments,
)
from django_spec_agents.widgets.replay_tool_call import replay_tool_call
from django_spec_agents.widgets.types.replay_call import ReplayCall
from django_spec_agents.widgets.types.replay_mode import ReplayMode
from django_spec_agents.widgets.types.replay_status import ReplayStatus


async def refresh(recipe, saved_data, *, viewer, toolsets, audit_logger, guard):
    at = datetime.datetime.now(datetime.UTC)
    arguments = resolve_arguments(recipe, at=at)
    results = {}
    for call in recipe.calls:
        replayed = await replay_tool_call(
            toolsets,  # built for this viewer
            ReplayCall(call.toolset, call.tool, arguments[call.id], call.side),
            AgentDeps(user=viewer),
            mode=ReplayMode.REFRESH,
            audit_logger=audit_logger,
            guard=guard,  # the ToolGuard the agent's runs use
        )
        if replayed.status == ReplayStatus.OK:
            results[call.id] = replayed.value
    outcomes = await asyncio.to_thread(evaluate_recipe, recipe, results, at=at)
    return apply_path_outcomes(saved_data, outcomes)
```

A call that gave no value is left out of `results`. Its paths then fail with
`missing_result`, and `apply_path_outcomes` empties every path that failed.

Use one instant for both, so the arguments and the expressions agree on the day. A
parameter is computed in the recipe's timezone:

| Kind | Value |
| --- | --- |
| `today` | the day, `2026-12-11` |
| `now` | the time, `2026-12-11T09:30:00+01:00` |
| `week_start`, `week_end` | the week's Monday and Sunday |
| `month_start`, `month_end` | the month's first and last day |
| `days_ago` | the day `n` days before today, for `n` from 0 to 3660 |

A path fails alone: its outcome holds a `RecipeError` instead of a value, and the others
still evaluate. `apply_path_outcomes` removes a failed path's key, or sets it to `None` in
a list so the other items keep their places. Never show a failed path's saved value
instead: it may hold what another user could read. For the same reason, a **frozen** path
shows every viewer what the saver saw, so check `frozen` before you share a widget.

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

## What an expression may use

JSONata answers differently on thin data than on full data: one match comes back bare
instead of as a list, and a total over nothing drops its key. An expression that was right
on the day it was written then breaks a widget weeks later. Profile 1 is the part of the
language where that cannot pass unseen, and where `jsonata-python` agrees with the
reference implementation. `lint_expression` lists what it refuses, and evaluation refuses
the same:

```python
from django_spec_agents.widgets.recipe import lint_expression

[issue] = lint_expression("{'hours': $sum(calls.shifts.items.hours)}")
issue.rule.value, issue.message
# empty: $sum of nothing is nothing, not 0; write $sum([ ... ])
```

| Rule | Refused | Write |
| --- | --- | --- |
| `singleton` | a list that answers bare for one match: `rows[done]`, `$distinct(rows)` | `[rows[done]]` |
| `empty` | a value that is nothing for no rows: `$sum(rows.hours)`, `$max(rows.hours)`, `rows[0].name` | `$sum([rows.hours])`, `$max(rows.hours) ?? null` |
| `division` | a divisor not tested for 0 | `$n = 0 ? null : $total / $n` |
| `function` | the clock, chance, `$eval`, whatever takes a regex, and a built-in passed as a value | a parameter for the clock |
| `regex`, `construct` | a regex, wildcards, `%`, transforms, `~>`, partial application | plain paths and functions |
| `literal` | a computed date picture or separator | a literal one |
| `prose` | cutting a value out of a result that is a text | nothing: freeze the path |
| `name`, `parameter` | a name that is unbound or taken, a parameter the recipe lacks | another name |
| `complexity`, `syntax` | what nests too deep to check, or does not parse | a shorter expression |

A list is also refused when the data shows it: `{'name': calls.rows.name}` fails with
`collapsed_list` when `calls.rows` is a list, since the expression expected one row.

Results compare by value with `same_value`: `8` equals `8.0`, `true` does not equal `1`,
and a sum of floats may differ in its last digits.

One difference from the reference implementation is known and not refused:
`$distinct([1, true])` takes `true` for `1`.

## Bounds

An expression is written by a model and runs on your server, so each one has a budget, a
`RecipeBounds` you may pass to `evaluate_recipe`:

| Bound | Default | Breach |
| --- | --- | --- |
| `results_bytes`, all the results together | 1,000,000 | `results_too_large` |
| `cpu_seconds`, per path | 2.0 | `timeout` |
| `depth` of nested evaluation, and of the answer | 200 | `too_deep` |
| `items` in any list or object | 10,000 | `too_many_items` |
| `value_size` of any value on the way, in nodes and characters | 4,000,000 | `value_too_large` |
| `output_bytes` of a path's answer | 65,536 | `output_too_large` |

A recipe holds at most 8 calls and 32 paths, and an expression 4,096 characters. The time
is checked between the steps of an expression, and one built-in over the largest list
allowed can overrun it by about a second.

A `RecipeError`'s message may quote the data it failed on. Log it, and serve its `code`.
