from __future__ import annotations

from datetime import timedelta

import pytest
from django.core.exceptions import ImproperlyConfigured
from django.http import HttpRequest

from django_spec_agents.widgets.widget_refresh_interval import widget_refresh_interval
from tests.widgets.record.testapp.models import TeamPolicy, TeamWidget


class _Every(TeamPolicy):
    def __init__(self, seconds: int) -> None:
        self.seconds = seconds

    def refresh_interval(self, request: HttpRequest, widget: TeamWidget) -> timedelta:
        return timedelta(seconds=self.seconds)


@pytest.mark.parametrize(
    ("policy", "seconds"),
    [(TeamPolicy(), 60), (_Every(10), 60), (_Every(0), 60), (_Every(900), 900)],
)
def test_a_policy_may_raise_the_floor_and_never_lower_it(policy: TeamPolicy, seconds: int) -> None:
    interval = widget_refresh_interval(policy, HttpRequest(), TeamWidget())

    assert interval == timedelta(seconds=seconds)


def test_an_async_interval_is_an_error_that_names_it() -> None:
    class Async(TeamPolicy):
        async def refresh_interval(self, request: HttpRequest, widget: TeamWidget) -> timedelta:  # ty: ignore[invalid-method-override]
            return timedelta(seconds=900)

    with pytest.raises(ImproperlyConfigured, match=r"Async\.refresh_interval must be sync"):
        widget_refresh_interval(Async(), HttpRequest(), TeamWidget())
