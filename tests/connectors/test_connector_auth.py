from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from asgiref.sync import sync_to_async

from django_spec_agents.connectors import TokenPair, connector_auth
from django_spec_agents.connectors.types.credential import Credential
from tests.connectors.testapp.models import TenantConnector


class _Store:
    def __init__(self, held: Credential | None) -> None:
        self.held = held
        self.asked: list[Any] = []

    async def get(self, connector: Any, user: Any) -> Credential | None:
        self.asked.append(user)
        return self.held

    async def save(self, connector: Any, user: Any, credential: Credential) -> None: ...

    async def revoke(self, connector: Any, user: Any) -> None: ...

    async def revoke_all(self, connector: Any) -> None: ...


@pytest.mark.django_db(transaction=True)
async def test_the_run_connects_as_its_user_with_the_pairs_access_token(member: Any) -> None:
    connector = await sync_to_async(TenantConnector.objects.create)(
        name="remote", url="https://mcp.example.com/mcp/"
    )
    later = datetime.now(UTC) + timedelta(hours=1)
    store = _Store(TokenPair(access_token="access", refresh_token="r", expires_at=later))
    auth = connector_auth(connector, store)
    ctx: Any = SimpleNamespace(deps=SimpleNamespace(user=member))
    assert await auth(ctx) == "access"
    assert store.asked == [member]
