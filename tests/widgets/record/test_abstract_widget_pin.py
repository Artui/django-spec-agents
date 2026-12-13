from __future__ import annotations

import pytest
from django.contrib.auth.models import AbstractBaseUser
from django.db import IntegrityError, transaction

from django_spec_agents.widgets.save_widget import save_widget
from django_spec_agents.widgets.types.widget_scope import WidgetScope
from tests.widgets.record.testapp.models import TeamPolicy, TeamWidgetPin
from tests.widgets.record.utils import live, request_as


def test_a_pin_is_one_viewers_own_and_they_hold_one_per_widget(
    member: AbstractBaseUser, admin: AbstractBaseUser
) -> None:
    draft = live("/total", "/note", scope=WidgetScope.SHARED)
    first = save_widget(TeamPolicy(), request_as(admin), draft)
    second = save_widget(TeamPolicy(), request_as(admin), draft)
    TeamWidgetPin.objects.create(user=member, widget=first, position=2)
    TeamWidgetPin.objects.create(user=member, widget=second, position=1)
    TeamWidgetPin.objects.create(user=admin, widget=first)

    assert [pin.widget for pin in TeamWidgetPin.objects.filter(user=member)] == [second, first]
    assert [pin.widget for pin in TeamWidgetPin.objects.filter(user=admin)] == [first]
    with pytest.raises(IntegrityError), transaction.atomic():
        TeamWidgetPin.objects.create(user=member, widget=first)
