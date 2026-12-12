# Saved widgets

A widget is a surface an agent drew: a card, a chart, a table. Its data came from tool
calls the model made. To show the same widget tomorrow, or to another person, the calls
run again with no model in the loop, each as the person who is looking.

This package holds the two parts of that which need no database: making one saved call,
and putting what came back into the widget's data. Storing a widget and its calls, and
serving a refresh, are the host's.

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
