from __future__ import annotations

from collections.abc import Iterable

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.http import HttpRequest

from django_spec_agents.widgets.abstract_widget import AbstractWidget
from django_spec_agents.widgets.abstract_widget_pin import AbstractWidgetPin
from django_spec_agents.widgets.types.widget_policy import WidgetPolicy
from django_spec_agents.widgets.types.widget_scope import WidgetScope


class TeamWidget(AbstractWidget):
    """A widget with the person who owns it, whoever saved it last."""

    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)

    @classmethod
    def widget_policy(cls) -> WidgetPolicy[TeamWidget]:
        return TeamPolicy()


class TeamWidgetProxy(TeamWidget):
    class Meta:
        proxy = True


class TeamWidgetPin(AbstractWidgetPin):
    widget = models.ForeignKey(TeamWidget, on_delete=models.CASCADE, related_name="pins")


class TeamPolicy(WidgetPolicy[TeamWidget]):
    """Members see and write their own widgets and see shared ones, which staff write too."""

    def visible(self, request: HttpRequest) -> Iterable[TeamWidget]:
        mine = Q(scope=WidgetScope.PERSONAL, owner=request.user)
        return TeamWidget.objects.filter(mine | Q(scope=WidgetScope.SHARED)).order_by("-saved_at")

    def can_write(self, request: HttpRequest, widget: TeamWidget) -> bool:
        if widget.scope == WidgetScope.SHARED and request.user.is_staff:
            return True
        return widget.owner_id == request.user.pk

    def new_widget(self, request: HttpRequest) -> TeamWidget:
        return TeamWidget(owner=request.user)
