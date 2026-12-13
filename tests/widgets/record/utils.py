from __future__ import annotations

from typing import Any

from django.contrib.auth.models import AbstractBaseUser
from django.http import HttpRequest
from django.test import RequestFactory

from django_spec_agents.widgets.recipe import Recipe, parse_recipe
from django_spec_agents.widgets.types.widget_draft import WidgetDraft
from django_spec_agents.widgets.types.widget_mode import WidgetMode
from django_spec_agents.widgets.types.widget_scope import WidgetScope

CATALOG = "https://example.test/catalog/v1"
DATA = {"total": 3, "note": "as of noon"}


def request_as(user: AbstractBaseUser) -> HttpRequest:
    request = RequestFactory().get("/")
    request.user = user
    return request


def drawn(data: Any = DATA, *more: dict[str, Any]) -> list[dict[str, Any]]:
    """The operations `render_a2ui` paints one surface with, and any `more` after them."""
    of = {"surfaceId": "orders"}
    root = {"id": "root", "component": "Text", "text": {"@path": "/total"}}
    return [
        {"version": "1.0", "createSurface": {**of, "catalogId": CATALOG}},
        {"version": "1.0", "updateComponents": {**of, "components": [root]}},
        {"version": "1.0", "updateDataModel": {**of, "path": "/", "value": data}},
        *more,
    ]


def recipe(*bound: str, frozen: tuple[str, ...] = ()) -> Recipe:
    call = {"id": "orders", "tool": "list_orders", "toolset": "specs", "side": "server"}
    path = {"calls": ["orders"], "expr": "$count(calls.orders)"}
    return parse_recipe(
        {
            "format": "widget-recipe",
            "version": 1,
            "language": "jsonata-2",
            "timezone": "Europe/London",
            "calls": [call] if bound else [],
            "paths": dict.fromkeys(bound, path),
            "frozen": list(frozen),
        }
    )


def live(
    *bound: str,
    frozen: tuple[str, ...] = (),
    scope: WidgetScope = WidgetScope.PERSONAL,
    title: str = "Orders",
) -> WidgetDraft:
    """A live draft of `DATA`, whose paths are `/total` and `/note`."""
    return WidgetDraft(
        title=title,
        scope=scope,
        mode=WidgetMode.LIVE,
        operations=drawn(),
        recipe=recipe(*bound, frozen=frozen),
    )


def snapshot(scope: WidgetScope = WidgetScope.PERSONAL) -> WidgetDraft:
    return WidgetDraft(title="Orders", scope=scope, mode=WidgetMode.SNAPSHOT, operations=drawn())
