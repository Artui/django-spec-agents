from __future__ import annotations

from typing import Any

import pytest
from asgiref.sync import sync_to_async
from django.contrib.auth.models import AbstractBaseUser

from django_spec_agents.connectors import (
    Credential,
    CredentialStore,
    credential_user,
    delete_connector,
)
from tests.connectors.testapp.models import TenantConnector

URL = "https://mcp.example.com/mcp"


class _Store:
    def __init__(self) -> None:
        self.held: dict[tuple[int, str | None], Credential] = {}

    async def get(self, connector: Any, user: Any) -> Credential | None:
        return self.held.get((connector.pk, _name(user)))

    async def save(self, connector: Any, user: Any, credential: Credential) -> None:
        self.held[(connector.pk, _name(user))] = credential

    async def revoke(self, connector: Any, user: Any) -> None:
        self.held.pop((connector.pk, _name(user)), None)

    async def revoke_all(self, connector: Any) -> None:
        if connector.pk is None:
            raise AssertionError("revoked after the row was deleted")
        for key in [key for key in self.held if key[0] == connector.pk]:
            del self.held[key]


def _name(user: Any) -> str | None:
    return None if user is None else user.username


class _RefusingStore(_Store):
    async def revoke_all(self, connector: Any) -> None:
        raise RuntimeError("upstream refused")


def _connector(owner: AbstractBaseUser | None) -> TenantConnector:
    return TenantConnector.objects.create(name="remote", url=URL, owner=owner)


async def _stored(store: CredentialStore, connector: Any, *users: AbstractBaseUser) -> None:
    for user in users:
        await store.save(connector, user, f"token-{user.username}")


@pytest.mark.django_db(transaction=True)
async def test_deleting_a_team_connector_revokes_every_members_and_the_shared_credential(
    member: AbstractBaseUser, other: AbstractBaseUser
) -> None:
    store = _Store()
    team, kept = await sync_to_async(lambda: (_connector(None), _connector(None)))()
    await _stored(store, team, member, other)
    await _stored(store, kept, member, other)
    store.held[(team.pk, None)] = "team-key"
    team_pk = team.pk

    await delete_connector(team, store)

    assert set(store.held) == {(kept.pk, "member"), (kept.pk, "other")}
    assert not await TenantConnector.objects.filter(pk=team_pk).aexists()
    assert await TenantConnector.objects.filter(pk=kept.pk).aexists()


@pytest.mark.django_db(transaction=True)
async def test_deleting_a_personal_connector_revokes_its_credential(
    member: AbstractBaseUser,
) -> None:
    store = _Store()
    personal = await sync_to_async(_connector)(member)
    await _stored(store, personal, member)

    await delete_connector(personal, store)

    assert store.held == {}


@pytest.mark.django_db(transaction=True)
async def test_deleting_a_shared_credential_connector_revokes_the_shared_credential(
    member: AbstractBaseUser,
) -> None:
    store = _Store()
    shared = await sync_to_async(
        lambda: TenantConnector.objects.create(name="team", url=URL, shared_credential=True)
    )()
    await store.save(shared, credential_user(shared, member), "team-key")
    assert store.held == {(shared.pk, None): "team-key"}

    await delete_connector(shared, store)

    assert store.held == {}


@pytest.mark.django_db(transaction=True)
async def test_a_refused_revoke_keeps_the_connector(member: AbstractBaseUser) -> None:
    store = _RefusingStore()
    team = await sync_to_async(_connector)(None)

    with pytest.raises(RuntimeError, match="upstream refused"):
        await delete_connector(team, store)

    assert await TenantConnector.objects.filter(pk=team.pk).aexists()
