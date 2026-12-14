from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from typing import Any, Literal

from pydantic_ai.toolsets import AbstractToolset, FunctionToolset

from django_spec_agents.widgets.actions.types.action_binding import ActionBinding
from django_spec_agents.widgets.actions.utils import dump_binding
from django_spec_agents.widgets.types.widget_mode import WidgetMode
from django_spec_agents.widgets.types.widget_scope import WidgetScope
from tests.widgets.record.testapp.models import TeamWidget
from tests.widgets.record.utils import CATALOG

PAY = ActionBinding(
    tool="set_status", toolset="tools", fixed={"status": "paid"}, context={"invoice": "/invoice"}
)
CLICK = {"invoice": 7}


def button(name: str = "mark_paid", context: Any = CLICK, **more: Any) -> dict[str, Any]:
    event = {"name": name} if context is None else {"name": name, "context": context}
    return {"id": name, "component": "Button", "action": {"event": event}, **more}


def surface(*components: dict[str, Any], data: Any = None) -> list[dict[str, Any]]:
    of = {"surfaceId": "invoices"}
    return [
        {"version": "1.0", "createSurface": {**of, "catalogId": CATALOG}},
        {"version": "1.0", "updateComponents": {**of, "components": list(components)}},
        {"version": "1.0", "updateDataModel": {**of, "path": "/", "value": data or {}}},
    ]


def widget(
    binding: ActionBinding | None = None, scope: WidgetScope = WidgetScope.PERSONAL, **fields: Any
) -> TeamWidget:
    """An unsaved widget of one button, `mark_paid`, bound where a binding is given."""
    actions = {} if binding is None else {"mark_paid": dump_binding(binding)}
    return TeamWidget(
        **{"pk": 1, "scope": scope, "mode": WidgetMode.LIVE, "actions": actions, **fields}
    )


BROKEN_SCHEMAS: list[dict[str, Any]] = [
    *({"properties": value} for value in (["status"], "status", 5, None)),
    *({"required": value} for value in (5, True, "invoice")),
    *({"properties": {"invoice": {"type": value}, "status": {}}} for value in (None, [{}], 5)),
    *(
        {"properties": {"invoice": {key: 5}, "status": {key: 5}}}
        for key in ("enum", "anyOf", "oneOf", "allOf", "$ref", "type")
    ),
]


def with_schema(toolset: AbstractToolset[Any], changed: dict[str, Any]) -> AbstractToolset[Any]:
    """The toolset as a server that writes these parts of its tools' schemas would offer it."""
    return toolset.prepared(
        lambda ctx, tools: [
            replace(tool, parameters_json_schema={**tool.parameters_json_schema, **changed})
            for tool in tools
        ]
    )


class Ledger:
    """A toolset of one writing tool, which keeps the arguments of every call it ran."""

    def __init__(self, answer: Callable[[], Any] = lambda: "saved", **tool: Any) -> None:
        self.calls: list[tuple[int, str, str | None]] = []

        def set_status(
            invoice: int, status: Literal["paid", "late"], note: str | None = None
        ) -> Any:
            self.calls.append((invoice, status, note))
            return answer()

        self.toolset: FunctionToolset[Any] = FunctionToolset(id="tools")
        self.toolset.add_function(set_status, **tool)
