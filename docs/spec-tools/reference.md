# Reference

`django_spec_agents.spec_tools` exports four symbols: `SpecToolset`,
`SpecCapability`, `AgentConventions` and the string `AGENT_TRANSPORT`. A django-service-specs spec declares
what it reads as `Parameter`s in its `reads` and `shapes`, documented with the
kernel. The deps a run
passes are the package's one
[`AgentDeps`](../reference/agent.md#django_spec_agents.AgentDeps), and the
doubles for driving a toolset through a real run loop are in
`django_spec_agents.testing`.

## `SpecToolset`

::: django_spec_agents.spec_tools.SpecToolset

### Subclassing `SpecToolset`

A project scoping an assistant to what one run may reach subclasses
`SpecToolset`, and these are the parts of it a subclass builds on. They are
public.

- **`get_tools(ctx)` and `call_tool(name, tool_args, ctx, tool)`**, pydantic-ai's
  toolset methods. Override `get_tools` to narrow the catalog a run is offered
  and `call_tool` to wrap a call, each delegating to `super()`: the run loop
  offers the model what `get_tools` returns and dispatches every call through
  `call_tool`.
- **`specs` and `id`**, read-only properties that answer at configuration time,
  with no run: `specs` is every tool the toolset was built with, whatever a
  `get_tools` override offers a given run.
- **The six seams**, each receiving the live `RunContext`:
  [`call_seeds`][django_spec_agents.spec_tools.SpecToolset.call_seeds],
  [`around_call`][django_spec_agents.spec_tools.SpecToolset.around_call] and
  [`translate_exception`][django_spec_agents.spec_tools.SpecToolset.translate_exception]
  cover the front half of a call,
  [`shape_page`][django_spec_agents.spec_tools.SpecToolset.shape_page],
  [`render_output`][django_spec_agents.spec_tools.SpecToolset.render_output] and
  [`enforce_result_bytes`][django_spec_agents.spec_tools.SpecToolset.enforce_result_bytes]
  the back half.
- **[`call_arguments()`][django_spec_agents.spec_tools.SpecToolset.call_arguments]**,
  for a seam or an `exception_map` handler: what the caller sent the call in progress.
- **[`raw_values_requested()`][django_spec_agents.spec_tools.SpecToolset.raw_values_requested]**,
  for a seam that writes a figure of its own: whether the call in progress asked for
  [raw values](quickstart.md#raw-values-to-compute-from).
- **[`AgentDeps.call_context`][django_spec_agents.AgentDeps.call_context]**, the
  run's context, of which every call is handed its own copy.

An attribute whose name starts with an underscore is not part of it, and a
minor release may rename one.

## `SpecCapability`

::: django_spec_agents.spec_tools.SpecCapability

## `AgentConventions`

::: django_spec_agents.spec_tools.AgentConventions

## `AGENT_TRANSPORT`

::: django_spec_agents.spec_tools.AGENT_TRANSPORT

## `testing`

Test doubles for driving a toolset through a real `Agent` run loop. See
[Running from a worker](background-runs.md#testing-it).

::: django_spec_agents.testing
