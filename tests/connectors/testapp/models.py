from __future__ import annotations

from collections.abc import Iterable
from ipaddress import IPv4Address, IPv6Address, ip_address

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.http import HttpRequest

from django_spec_agents.connectors import AbstractConnector, ConnectorPolicy, UrlPolicy

# The DNS the tests answer: host to addresses, changed between a save and a connect.
DNS: dict[str, list[str]] = {}


class FakeDnsPolicy(UrlPolicy):
    """The default policy, resolving a name through `DNS` instead of the network."""

    def resolve(self, host: str, port: int) -> tuple[IPv4Address | IPv6Address, ...]:
        if host not in DNS:
            return super().resolve(host, port)
        return tuple(ip_address(address) for address in DNS[host])


class TenantConnector(AbstractConnector):
    """A personal connector when `owner` is set, a team one when it is not."""

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.CASCADE
    )

    @classmethod
    def connector_policy(cls) -> ConnectorPolicy[TenantConnector]:
        return PersonalAndTeamPolicy()

    @classmethod
    def url_policy(cls) -> UrlPolicy:
        return FakeDnsPolicy()


class PersonalAndTeamPolicy:
    """Members connect personal servers, staff connect team ones; only staff always allow."""

    def visible(self, request: HttpRequest) -> Iterable[TenantConnector]:
        return TenantConnector.objects.filter(Q(owner=request.user) | Q(owner=None)).order_by("pk")

    def can_write(self, request: HttpRequest, connector: TenantConnector) -> bool:
        if connector.owner_id is None:
            return request.user.is_staff
        return connector.owner_id == request.user.pk

    def new_connector(self, request: HttpRequest) -> TenantConnector:
        return TenantConnector(owner=None if request.user.is_staff else request.user)

    def can_always_allow(
        self, request: HttpRequest, connector: TenantConnector, tool_name: str
    ) -> bool:
        return request.user.is_staff
