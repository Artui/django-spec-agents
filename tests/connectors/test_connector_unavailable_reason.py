from __future__ import annotations

from typing import Any

from django.utils.translation import gettext_lazy, override

from django_spec_agents.connectors import connector_unavailable_reason
from tests.connectors.conftest import request_as
from tests.connectors.testapp.models import PersonalAndTeamPolicy, TenantConnector


class _Says(PersonalAndTeamPolicy):
    def __init__(self, reason: Any) -> None:
        self.reason = reason

    def unavailable_reason(self, request: Any, connector: Any) -> Any:
        return self.reason


def _asked(policy: Any) -> str | None:
    return connector_unavailable_reason(policy, request_as(None), TenantConnector(name="remote"))


def test_the_text_is_returned_as_the_policy_wrote_it() -> None:
    assert _asked(_Says("Not <b>approved</b> ")) == "Not <b>approved</b> "


def test_none_and_a_policy_without_the_method_are_both_no_reason() -> None:
    assert _asked(_Says(None)) is None
    assert _asked(PersonalAndTeamPolicy()) is None


def test_a_lazy_translation_is_text_in_the_language_of_the_request() -> None:
    with override("de"):
        reason = _asked(_Says(gettext_lazy("Yes")))

    assert type(reason) is str
    assert reason == "Ja"
