from __future__ import annotations

from datetime import timedelta

from django.http import HttpRequest

from django_spec_agents.widgets.types.min_widget_refresh_interval import (
    MIN_WIDGET_REFRESH_INTERVAL,
)
from django_spec_agents.widgets.types.widget_policy import WidgetPolicy
from django_spec_agents.widgets.types.widget_t import WidgetT


def widget_refresh_interval(
    policy: WidgetPolicy[WidgetT], request: HttpRequest, widget: WidgetT
) -> timedelta:
    """The policy's `refresh_interval` for `widget`, never under `MIN_WIDGET_REFRESH_INTERVAL`."""
    return max(MIN_WIDGET_REFRESH_INTERVAL, policy.refresh_interval(request, widget))


__all__ = ["widget_refresh_interval"]
