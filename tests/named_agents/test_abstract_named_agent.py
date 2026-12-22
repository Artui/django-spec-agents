from __future__ import annotations

from typing import Any

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, models

from django_spec_agents.named_agents import MAX_HANDLE_LENGTH, AbstractNamedAgent
from tests.named_agents.testapp.models import TeamAgent


@pytest.mark.parametrize("handle", ["triage", "ana-assistant", "bot_2", "7", "a" * 64])
def test_a_segment_safe_handle_is_saved(sponsor: Any, handle: str) -> None:
    TeamAgent.objects.create(handle=handle, agent_id="a", identity_key="k", sponsor=sponsor)

    assert TeamAgent.objects.get().handle == handle


@pytest.mark.parametrize(
    "handle",
    ["", "Triage", "tri age", "a/b", "a.b", "-a", "tria\u00e9", "triage\n", "a" * 65],
)
def test_a_handle_that_is_not_one_is_refused_on_save(sponsor: Any, handle: str) -> None:
    with pytest.raises(ValidationError):
        TeamAgent.objects.create(handle=handle, agent_id="a", identity_key="k", sponsor=sponsor)

    assert not TeamAgent.objects.exists()


def test_two_agents_never_share_a_handle(triage: TeamAgent) -> None:
    with pytest.raises(IntegrityError):
        TeamAgent.objects.create(handle="triage", agent_id="other", identity_key="other")


def test_the_base_declares_no_relation_and_starts_enabled() -> None:
    relations = [f.name for f in AbstractNamedAgent._meta.get_fields() if f.is_relation]

    assert relations == []
    assert (TeamAgent().enabled, TeamAgent().paused_reason) == (True, "")
    assert isinstance(AbstractNamedAgent._meta.get_field("handle"), models.CharField)
    assert MAX_HANDLE_LENGTH == 64
