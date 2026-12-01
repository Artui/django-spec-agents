# Links between tools

A selector's `affordances` say, for each row, whether an operation is possible on it. When
the operation is a spec this toolset also serves, the row says which tool to call and with
what, so the model acts on the row without working out the arguments itself. This is the
rule django-spec-mcp follows, so a spec mounted on both answers the same `affordances`.

```python
from django_service_specs import SelectorKind, SelectorSpec, ServiceSpec, SpecLink

cancel_order = ServiceSpec(service=cancel, reads=..., permissions=...)
list_orders = SelectorSpec(
    kind=SelectorKind.LIST,
    selector=orders,
    presenter=order_presenter,
    affordances={"cancel": cancel_order},
    permissions=...,
)

toolset = SpecToolset({"list_orders": list_orders, "cancel_order": cancel_order})
```

Each row of `list_orders` then reads:

```json
{
  "number": "A-1",
  "affordances": {
    "cancel": {"available": true, "tool": "cancel_order", "arguments": {"number": "A-1"}}
  }
}
```

## Which links name a tool

- **The link is available.** A refused one keeps its `available`, `code` and `reason`, and
  names no tool: there is nothing to call.
- **One tool of this toolset holds the target**, matched by the compiled spec's identity
  (`kernel_spec`), not by its name or by equality. A target no tool holds keeps its plain
  answer. A target two tools hold has no one name: it keeps its plain answer, and the
  `django_spec_agents.spec_tools` logger warns.
- **`arguments` are the row's values for the target's reads**, bound by the kernel's
  `link_bindings`: a read binds to the field a `SpecLink(arguments=...)` names, else to the
  field of its name. A read the target's `tool_server_arguments` fill is left out, since
  the model cannot send it.

## Read before the projection

The arguments are read off the presented row before the audience projection, as spec-mcp
reads them, so a field the output formats for the model still links with the value the
target takes. A field marked `HIDDEN` never reaches a link: the kernel refuses a link bound
to one, and the toolset refuses that spec when it is built, naming the tool.

The tool's return schema names an optional `tool` and `arguments` on each linked answer.
