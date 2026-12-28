# Tools

## Registering one

A tool is a plain typed callable registered on a `ToolRegistry`:

```python
from django_spec_agents import ToolCategory, ToolRegistry, tool

registry = ToolRegistry()


@tool(registry, category=ToolCategory.UI_READ)
def find_order(order_id: int) -> dict:
    """Look up an order by id."""
    ...
```

The name defaults to the function's name, and the description to the first
paragraph of its docstring; both can be overridden. Registering a name twice
raises `ValueError` rather than shadowing.

The name you register is the name the model is offered, and the one the
[tool guard](policy.md), the audit record and the tool catalog use. An explicit
`description=` is what the model reads in place of the docstring, an empty one
excepted: some supported Pydantic-AI versions treat it as none. A tool with
no `description=` is offered exactly what Pydantic-AI derives from the
docstring, which keeps more than the first paragraph the registry's own
`description` holds. A `description=` identical to
that first paragraph is indistinguishable from none, so the model gets the
fuller text.

`ToolRegistry` state lives on the **instance** — a transport holds one, and
tests build a fresh one per scenario. There is no global registry.

## Tools must be typed

The registry derives each tool's JSON Schema from the signature at registration
time, so **every parameter and the return need a concrete annotation**. There is
no `**kwargs: Any` escape hatch: an untyped parameter has no schema, and the
model would be guessing.

Sync and async callables both work. `ToolRegistry.acall` dispatches either; `ToolRegistry.call` is the sync entry point and raises `TypeError` for an async tool.

## Metadata, and where it surfaces

`@tool` takes five pieces of metadata beyond name and description. All of them
end up as JSON-Schema extension keys, because a schema is the one channel that
reaches a client without inventing a side channel:

| Argument | Schema key | What it is for |
| --- | --- | --- |
| `destructive=True` | `x-destructive` | This tool mutates. AG-UI has no native destructive-tool concept, so it is stamped at the schema root and read client-side to gate execution behind a confirmation — and server-side by the [tool guard](policy.md), for a tool whose schema is the only place its author said so. |
| `category=` | `x-category` | Coarse grouping (`ToolCategory`) so a frontend can group or filter, or a system prompt can reason about capability classes. |
| `confirm="Activate this project?"` | `x-confirm` | The confirmation prompt shown instead of a generic "Run *tool*?". |
| `summary="Query orders"` | `x-summary` | A short display label shown on a tool-call card instead of the raw tool name. |
| `summary_template="Search orders for {query}"` | `x-summary-template` | A label whose `{name}` placeholders a client fills from the call's top-level arguments, keeping `summary` when one is missing or not a scalar. Every placeholder must name a parameter: registering the tool raises `ValueError` otherwise. The values are interpolated raw. |

**`category` does not gate anything.** It is advisory metadata for grouping and
policy; `destructive` is the flag that drives the approval gate.

There is a sixth key that is *not* a schema stamp: `DESTRUCTIVE_METADATA_KEY`
(`"django_spec_agents.destructive"`) rides pydantic-ai's `ToolDefinition`
metadata rather than the schema, because metadata is the channel a *bridge*
controls where the schema belongs to the tool's author. It is read
**server-side** at `prepare_tools` time by the [tool guard](policy.md), which
needs destructiveness for tools whose flag doesn't come from the `@tool`
registry at all — a bridged MCP tool, whose `readOnlyHint` and `destructiveHint`
annotations the bridge maps onto this key.

A registry tool's own `destructive=True` never travels either channel: it stays
on the spec, and the guard reads it from the registry directly. What reaches the
guard through the schema is the case where `build_input_schema` was used
[on its own](#deriving-a-schema-on-its-own) and the tool attached through
`toolsets=`.

## The tool catalog

Server-side tools execute server-side, so their JSON Schema never reaches the
browser — which means a web component can't read an `x-summary` off it. That is
what `build_tool_catalog` is for: a list of
`{"name", "summary", "summary_template"?, "description"?, "arguments"?, "result"?}` entries a
frontend fetches to label tool-call cards. `summary_template` is present only for a registry tool that sets
`@tool(summary_template=…)`.

`summary` is always present, resolved through a fallback chain — for registry
tools, `@tool(summary=…)` then a prettified name; for the tools of the server
passed as `mcp_server=`, `display_name` then `title` then a prettified name.

```python
from django_spec_agents import build_tool_catalog

catalog = build_tool_catalog(
    registry,
    mcp_server=server,
    service_specs=specs,
    user=request.user,
    request=request,
)
```

### Whose tools the catalog shows

**An MCP server's tools are shown as the server lists them to `user`.** The catalog asks the
server's own listing, so it leaves out what that listing hides from them, by the server's
`tool_gate` or under `FILTER_LISTINGS_BY_PERMISSIONS`. Under `PER_CALLER_TOOL_SCHEMAS`, a tool's
`arguments` are the ones declared to them. A tool that an `affordances` condition makes unavailable
right now stays in, since it may be called later in the conversation.

- **A server that uses any of the three needs a `user`.** Without one, `build_tool_catalog` raises
  `ValueError` rather than show everything. For a visitor who is not logged in, pass Django's
  `AnonymousUser()`. A server that uses none of them lists the same tools for everyone, and needs
  no `user`.
- **Pass the `request` too**, if your gate or a permission check reads it.
- **A service spec under a hidden tool's name is left out too.** The server's tools claim their
  names for everyone.
- **Registry tools and service specs are the same for everyone.** Only the MCP server's tools
  depend on `user`.
- **Build it outside the event loop**, in a sync view or through `sync_to_async`, since the server's
  checks may query the database.

### Argument display

An entry may also carry `arguments`, which says how to show each argument of a call:
its `title`, its `format`, the labels of its choices and whether to hide it. An object
says the same of each of its fields, under `properties`, and a list of its elements,
under `items`. These are the keys a tool's input schema itself uses, so a client reads the same
ones off a client tool's parameter schema:

```json
{
  "name": "file_ticket",
  "summary": "File a ticket",
  "arguments": {
    "due_date": {"format": "date"},
    "status": {"oneOf": [{"const": "open", "title": "Open"}, {"const": "done", "title": "Done"}]},
    "note": {"title": "Note text", "x-hidden": true},
    "billing": {
      "properties": {
        "street": {"title": "Street and number"},
        "since": {"format": "date"}
      }
    },
    "contacts": {"items": {"properties": {"born": {"format": "date"}}}}
  }
}
```

It is a projection of the tool's input schema and carries those six keys only, at every
level, so the catalog shows a client no more of a tool than they need. An argument or a
field with nothing to say is left out, and an entry with nothing to project has no
`arguments` key at all. Titles and labels given as `gettext_lazy` strings are rendered when the
catalog is built, in the language active then, so a view that builds it per request
serves each request its own language.

**Nested values are resolved here.** A `$ref` and a nullable union are read through, so
a client never needs `$defs` and is never sent a `$ref`, a `type` or a `required`. A
nested field's title is the field's own: a `billing: Address` is not titled "Address".

**Fields are read to three levels.** The arguments are the first level, an object's
fields are one level deeper, and so are the fields of a list's elements, while the list
itself, and a list inside it, stays at its own level. Nothing below the third level is
sent, which is also where a model that refers to itself ends. A list is followed through
three lists deep. The values of a mapping (`dict[str, Address]`) and of a fixed tuple are
not described, and neither is a union of two types, unless they are objects.

**A union of objects is read as one object with the fields of each.** A routine's `schedule`, for
example, is a weekly or an interval schedule, and both sets of fields are sent under `properties`.
When two of them describe the same field differently, that field is left out.

What each source states:

| Source | `title` | `format` | choice labels | `x-hidden` |
| --- | --- | --- | --- | --- |
| a `@tool`, hand-built schema | `Field(title=...)` | `date`, `datetime` | `Enum`, Django choices, `Literal` | `Field(json_schema_extra={"x-hidden": True})` |
| a `@tool`, `SchemaStrategy.PYDANTIC` | `Field(title=...)` | whatever pydantic states | only a schema that titles them | as hand-built |
| an MCP server's tool, a service spec | `json_schema_extra={"title": ...}` | the parameter's `format` | labelled `choices` | `json_schema_extra={"x-hidden": True}` |

The table holds at every level, but a hand-built schema states nothing about the fields
of a pydantic model, a dataclass or a `TypedDict`, so a `@tool` taking one needs
`SchemaStrategy.PYDANTIC` for its nested fields to be described. Set `x-hidden` on the
argument or the field, never in the model's own `model_config`: there it hides nothing,
and pydantic then drops the same flag from an argument of that model.

A title that only prettifies the argument's name, as pydantic gives every field, is
left out, and so are choices whose titles only repeat their values, as a `Literal`'s
do. Pydantic labels no enum on its own, so a `PYDANTIC` tool's choices show their
values. A kernel parameter has no title or hidden flag of its own, so a spec's
argument carries one only where its `Parameter` states it in `json_schema_extra`. An
MCP tool's argument the server fills, from a pool seed or `server_arguments`, is never
listed. A service spec's arguments are read as declared, under the default pool seeds:
a transport's own seeds or server arguments do not narrow them. An MCP tool's
arguments are the ones its server lists, and a service spec's are asked under the
stamp the agent lists it with: transport `"agent"` (`AGENT_TRANSPORT`), the tool's
name as `action` and no request. So a filter a FilterSet's `filters_for_call` drops
from either listing is not listed here either.

### Result display

A spec tool's entry, from `service_specs=` or `mcp_server=`, may also carry `result`,
which says what each field of a result row is for, so a client can lay a list out as
titled rows without reading the values:

```json
{
  "name": "list_invoices",
  "summary": "List invoices",
  "result": {
    "rows": "items",
    "fields": {
      "id": {"role": "handle"},
      "number": {"role": "label"},
      "due_at": {"role": "content", "kind": "moment"}
    }
  }
}
```

`fields` is the kernel's `output_field_roles` for the spec: each field's `role`
(`label`, `handle`, or `content` for a field with a kind) and its `kind` (`moment`,
`duration`, or whatever a host's `ValueFormatter` declares). It is read off the same
audience projection the payload goes through, an MCP tool's binding's for an MCP
server's tool, so it names only fields the row declares and leaves out what the
projection hides. A row may carry fewer: a spec's `shapes` can narrow it, and a field
that is not always present can be missing. Only a row's top level is described;
hidden fields, and plain content with no kind, are left out. A field keeps its `kind` on a
call that sent [`raw_values`](spec-tools/quickstart.md#raw-values-to-compute-from), where
its value arrives without formatting. A spec that presents
affordances adds an `affordances` object to each row, and `fields` names it a handle,
`"affordances": {"role": "handle"}`: it says what may be called on the row, so a
display leaves it out with the other handles.

`rows` names the payload key holding the rows, `"items"`, whenever the result is a
list: a list selector, paged or not, a service declaring `many` or `returns_many`, and
a service re-read through a list `output_selector_spec`. It is absent when the result
is one row. A
registry tool, and a spec with no field to describe, has no `result` key. The schemas
the model and an MCP client read are unchanged: `result` is for a display only.

`result` is worked out once per process, so a serializer whose `get_fields` depends on
settings, the database or the language keeps its first result until restart.

### What the catalog does not cover

**Only the sources above.** A tool reaching the agent through a transport's
`capabilities=` / `toolsets=` — an arbitrary `AbstractToolset` attached directly
— is not listed, and its card falls back to a prettified tool name.

**The catalog does not go looking for those toolsets.** Pydantic-AI's
enumeration is `AbstractToolset.get_tools`, which is `async` and takes a
`RunContext`; the catalog is built from a view, with no run in sight. Enumerating "the toolsets we recognise" and skipping the rest
would produce a catalog that *looks* complete and is not — the failure this
stack spends its time removing, traded for cosmetics.

**Add a `FunctionToolset` of your own with `build_toolset_catalog`**, which needs no run. It gives
the same entries for one toolset, such as the routine tools of `authoring_toolset`. Build the
toolset per request, for a caller whose run is offered it, and keep the entry of a name the
catalog already has:

```python
from django_spec_agents import build_tool_catalog, build_toolset_catalog

catalog = build_tool_catalog(registry)
taken = {entry["name"] for entry in catalog}
catalog += [entry for entry in build_toolset_catalog(toolset) if entry["name"] not in taken]
```

**Route spec tools through a covered source instead.** A `SpecToolset` or
`SpecCapability` passed to django-ag-ui's `service_specs=` (0.30+) is attached
as itself *and* enumerated here, so it keeps its labels.

An unlabelled card is a **degraded label, not a broken call**: the tool executes
normally and the frontend shows a prettified name.

## Deriving a schema on its own

`build_input_schema` is the same derivation the registry runs, exposed for
projects that want a tool's schema outside the registration flow:

```python
from django_spec_agents import build_input_schema

schema = build_input_schema(find_order, destructive=False, category=ToolCategory.UI_READ)
```

A leading `ctx: RunContext[...]` parameter is **not** a tool argument and is
left out of the schema: pydantic-ai fills it from the run, so advertising it
would ask the model to invent a value for something it cannot supply. Dispatch
follows the same rule — `registry.call(name, arguments, ctx=ctx)` binds it from
the caller, and a tool that declares one and is dispatched without a `ctx`
raises rather than being handed `None`.

### What the hand-built schema carries

The default derivation maps `str`, `int`, `float`, `bool`, `list[T]` (and
`tuple`, `set`, `frozenset`), `dict`, `X | None` and other unions, and these, for a
readable view of the arguments:

| Type | Schema |
| --- | --- |
| `datetime.date` | `{"type": "string", "format": "date"}` |
| `datetime.datetime` | `{"type": "string", "format": "date-time"}` |
| an `Enum`, Django `TextChoices` / `IntegerChoices`, or `Literal[...]` | `oneOf: [{"const": value, "title": ...}]`, plus `type` when every value shares one |

A choice's `title` is its `label`; a plain `Enum` member's is its name, `"RED"`; a
`Literal` value's is its text, `"fast"` or `"1"`. A `gettext_lazy` label stays lazy in
the schema, so the tool catalog resolves it in each request's language; serialise the
schema with an encoder that knows lazy strings (`DjangoJSONEncoder`). An enum alias adds
no option of its own, and a value that does not serialise to JSON turns the whole
fragment empty.

Anything else, a model say, is an empty fragment: it constrains nothing and stays
wire-valid.

`Annotated[T, ...]` is read as `T` plus what its metadata maps to:

| Metadata | Schema keys |
| --- | --- |
| `Field(description=...)`, `Field(title=...)`, `Field(examples=...)` | `description`, `title`, `examples` |
| `ge`, `gt`, `le`, `lt`, `multiple_of` (a `Field`'s, or `annotated_types`' `Ge`, `Interval` and so on) | `minimum`, `exclusiveMinimum`, `maximum`, `exclusiveMaximum`, `multipleOf` |
| `min_length`, `max_length` (or `annotated_types.Len`) | `minLength` / `maxLength` on a string, `minItems` / `maxItems` on a list, `minProperties` / `maxProperties` on a dict, nothing on a union |
| `pattern`, a string or a compiled `str` pattern | `pattern` |

A `title` appears only when the `Field` passes one. Of `json_schema_extra`, only
`{"x-hidden": True}` is carried, as `x-hidden` (`X_HIDDEN_KEY`) on the property: a
readable view of the arguments leaves it out, a raw one keeps it, and the model is
still offered it. Other `Field` arguments (`alias`, the rest of `json_schema_extra`,
`deprecated`) are not carried, nor is any other metadata, such as a plain string.

A `Field` given as the parameter's default, `n: int = Field(ge=1)`, reads as one
inside `Annotated` does, after the annotation's own metadata, so its keys win. A
`Field` with no default makes the parameter required, as pydantic does, and
`ToolRegistry.call` refuses a call that omits it with `TypeError`. A `Field`
with a default shows it as `default`, in JSON mode (left out when it does not
serialise), and a `default_factory` makes the parameter optional with no
`default` shown. An omitted one reaches the tool as that default, or as a fresh
value from the factory, never as the `FieldInfo` itself. A plain
default, `n: int = 1`, makes the parameter optional and is not shown. A string or forward reference
nested in an annotation, `Annotated["int", Field(ge=1)]` or `list["int"]`, is
resolved in the globals the top level is evaluated in: the module of the function
`inspect.signature` reads, through a decorator's `__wrapped__`, a
`functools.partial`'s `func` or a callable instance's `__call__`. One that does
not resolve is an empty fragment, as an unknown type is. Every value carried serialises to
JSON: a bound that is not an `int` or `float` (a `Decimal`, a `date`), or is
infinite or NaN, is left out, and `examples` are rendered as pydantic renders
them (a `Decimal` as its string), or left out when they do not serialise or
hold an infinite or NaN float.

### Choosing a strategy

`schema_strategy=` picks the derivation in three places: on
`build_input_schema` for one call, on `ToolRegistry(schema_strategy=...)` for
every binding the registry derives, and on one tool, as
`@tool(schema_strategy=...)` or `ToolSpec(schema_strategy=...)`. A tool's own
strategy wins over its registry's; a tool that sets none (`None`, the default)
takes the registry's. So one registry can hold tools of both strategies:

```python
registry = ToolRegistry()  # hand-built, the default


@tool(registry, schema_strategy=SchemaStrategy.PYDANTIC)
def place_order(order: OrderDraft) -> Order: ...  # pydantic's schema, $defs and all


@tool(registry)
def find_order(n: int) -> list[Order]: ...  # the registry's hand-built schema
```

It takes a `SchemaStrategy`:

- `SchemaStrategy.HAND_BUILT`, the default: the mapping above.
- `SchemaStrategy.PYDANTIC`: a pydantic model over the same parameters (the
  `RunContext` and `*args` / `**kwargs` left out), with extra keys forbidden, and
  its `model_json_schema()`. It carries whatever pydantic does, models and enums
  included: `format` on a date, all of `json_schema_extra` (so `x-hidden` too), but
  an enum or choices class as a `$defs` `enum` list with no labels, and a `title`
  made from every parameter's name (`"Due Date"` for `due_date`).

Under either, a property is keyed by its parameter's name, never by a `Field`
alias (`alias=` or `validation_alias=`), because `ToolRegistry.call` binds the
arguments by name: `s: Annotated[str, Field(alias="other")]` is advertised as
`s`, and a payload keyed `other` is refused. The pydantic strategy passes
`by_alias=False`, so a nested model's fields are keyed by name too.

The `x-*` keys are stamped at the root under either. The strategy shapes the
schema `build_input_schema` returns and `ToolBinding.input_schema`; the schema the
agent offers the model for an `@tool` tool is pydantic-ai's own under both.

For this tool:

```python
def find_order(
    n: Annotated[int, Field(description="How many.", ge=1)],
    note: str | None = None,
) -> list[Order]: ...
```

the hand-built strategy gives a flat schema with no titles, `nullable` for
`X | None`, and no defaults but a `Field`'s:

```json
{
  "type": "object",
  "properties": {
    "n": {"type": "integer", "description": "How many.", "minimum": 1},
    "note": {"type": "string", "nullable": true}
  },
  "additionalProperties": false,
  "x-category": "other",
  "required": ["n"]
}
```

and `schema_strategy=SchemaStrategy.PYDANTIC` gives pydantic's, with a `title`
on the root (the function's name) and on each property, `anyOf` with a `null`
branch for `X | None`, the default, and a nested model or enum under `$defs`,
reached by `$ref`:

```json
{
  "additionalProperties": false,
  "properties": {
    "n": {"description": "How many.", "minimum": 1, "title": "N", "type": "integer"},
    "note": {
      "anyOf": [{"type": "string"}, {"type": "null"}],
      "default": null,
      "title": "Note"
    }
  },
  "required": ["n"],
  "title": "find_order",
  "type": "object",
  "x-category": "other"
}
```

**Where they differ in failing.** Under both, an annotation that does not
evaluate at the top level, `x: Missing` (in a module with `from __future__
import annotations`, any unresolvable name), raises `NameError` from
`inspect.signature`, so at registration for a `ToolRegistry`. Past that, the
hand-built strategy does not raise on a type: what it cannot map, or a nested
reference that does not resolve, is an empty fragment. The pydantic strategy raises at
derivation, so at registration for a `ToolRegistry`, where pydantic does: a type
it cannot build a schema for (`PydanticSchemaGenerationError`), a reference that
does not resolve (`NameError`), and a parameter pydantic would not keep as a
field, a leading underscore or `model_config` (`TypeError`, rather than a schema
silently missing an argument). A default that is not JSON-serialisable is left
out of its schema, with pydantic's warning.

Pick the hand-built strategy for a schema that stays as it is across pydantic
releases and does not fail a registration on a type it cannot map; pick
pydantic's when a client should see what the agent's own validation sees,
nested models and enums included, bar one difference: a field is keyed by its
parameter's name, not by a `Field` alias, where the agent's validation reads the
alias.

See the [registry reference](reference/registry.md) for the full signatures.
