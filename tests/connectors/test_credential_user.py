from __future__ import annotations

from typing import Any

from django_spec_agents.connectors import credential_user
from tests.connectors.testapp.models import TenantConnector


def test_a_shared_credential_is_kept_under_no_user(member: Any) -> None:
    shared = TenantConnector(name="team", shared_credential=True)

    assert credential_user(shared, member) is None


def test_a_connector_by_default_keeps_each_users_own(member: Any) -> None:
    assert credential_user(TenantConnector(name="mine"), member) is member
