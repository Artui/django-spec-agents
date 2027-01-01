from __future__ import annotations

from abc import abstractmethod
from collections.abc import Iterable
from datetime import timedelta
from typing import Generic, Protocol, TypeVar

from django.db import models
from django.http import HttpRequest

from django_spec_agents.types.managed import Managed
from django_spec_agents.widgets.types.min_widget_refresh_interval import (
    MIN_WIDGET_REFRESH_INTERVAL,
)

_WidgetT = TypeVar("_WidgetT", bound=models.Model)


class WidgetPolicy(Protocol, Generic[_WidgetT]):
    """Who sees which widgets, and who may save what: the consumer's, never a default.

    Subclass it: the first three methods are yours to write, and the others have an
    answer you may change.
    """

    @abstractmethod
    def visible(self, request: HttpRequest) -> Iterable[_WidgetT]:
        """Every widget the caller may see, personal and shared."""
        ...

    @abstractmethod
    def can_write(self, request: HttpRequest, widget: _WidgetT) -> bool:
        """Whether the caller may save `widget`, a new unsaved one or an existing row."""
        ...

    @abstractmethod
    def new_widget(self, request: HttpRequest) -> _WidgetT:
        """An unsaved widget carrying what your model adds, such as its owner and tenant."""
        ...

    def allows_shared_snapshot(self, request: HttpRequest, widget: _WidgetT) -> bool:
        """Whether the caller may share this snapshot, whose viewers all see the saver's data."""
        return False

    def keeps_viewer(self, request: HttpRequest, widget: _WidgetT) -> bool:
        """Whether anyone would still see `widget`, taken back as personal; no says delete it."""
        return True

    def refresh_interval(self, request: HttpRequest, widget: _WidgetT) -> timedelta:
        """The shortest time between one viewer's refreshes; under 60 seconds counts as 60."""
        return MIN_WIDGET_REFRESH_INTERVAL

    def managed(self, request: HttpRequest, row: _WidgetT) -> Managed | None:
        """Who manages `row`, to label it with: it locks nothing, as `can_write` decides that.

        It is sync. `who_manages` answers `None` for an async one and logs an error.
        """
        return None


__all__ = ["WidgetPolicy"]
