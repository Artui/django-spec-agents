from __future__ import annotations

from typing import TypeVar

from django_spec_agents.widgets.abstract_widget import AbstractWidget

WidgetT = TypeVar("WidgetT", bound=AbstractWidget)
