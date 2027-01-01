from __future__ import annotations

import socket
from collections.abc import Iterable
from dataclasses import dataclass
from ipaddress import (
    IPv4Address,
    IPv4Network,
    IPv6Address,
    IPv6Network,
    ip_address,
    ip_network,
)
from urllib.parse import urlsplit

from django_spec_agents.connectors.connector_url_refused_error import ConnectorUrlRefusedError
from django_spec_agents.connectors.types.metadata_addresses import METADATA_ADDRESSES
from django_spec_agents.utils import sync_answer

_DEFAULT_PORTS = {"https": 443, "http": 80}
# NAT64, SIIT and IPv4-compatible forms: the low 32 bits are the IPv4 address reached.
_EMBEDS_IPV4 = (ip_network("64:ff9b::/96"), ip_network("::ffff:0:0:0/96"), ip_network("::/96"))


@dataclass(frozen=True)
class UrlPolicy:
    """Where a connector may point: `schemes` (https) to global addresses only, checked on save
    and again on every connect. `allowed_networks` widens it to ranges that are not global,
    such as a trusted private one; a metadata address stays refused.
    """

    schemes: frozenset[str] = frozenset({"https"})
    allowed_networks: tuple[IPv4Network | IPv6Network, ...] = ()

    def check_url(self, url: str) -> None:
        """Refuse `url` unless its form passes and every address its host resolves to does."""
        host, port = self.check_form(url)
        self.check_addresses(self.resolve(host, port))

    def check_form(self, url: str) -> tuple[str, int]:
        """The host and port of `url`; refuses another scheme, userinfo or a missing host."""
        parts = urlsplit(url)
        scheme = parts.scheme.lower()
        if scheme not in self.schemes:
            allowed = ", ".join(sorted(self.schemes))
            raise ConnectorUrlRefusedError(
                f"A connector URL must use {allowed}, not {scheme or 'no scheme'}."
            )
        if parts.username is not None:
            raise ConnectorUrlRefusedError(
                "A connector URL carries no credentials; the credential store holds them."
            )
        try:
            port = parts.port
        except ValueError as error:
            raise ConnectorUrlRefusedError(f"A connector URL has a bad port: {error}.") from None
        if not parts.hostname:
            raise ConnectorUrlRefusedError("A connector URL names a host.")
        return parts.hostname, port or _DEFAULT_PORTS.get(scheme, 443)

    def resolve(self, host: str, port: int) -> tuple[IPv4Address | IPv6Address, ...]:
        """Every address `host` resolves to; an override answers for DNS in tests."""
        try:
            return (ip_address(host),)
        except ValueError:
            pass
        try:
            infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except OSError as error:
            raise ConnectorUrlRefusedError(f"{host} does not resolve: {error}.") from None
        return tuple(dict.fromkeys(ip_address(info[4][0]) for info in infos))

    def check_addresses(self, addresses: Iterable[IPv4Address | IPv6Address]) -> None:
        """Refuse unless there is an address and `address_allowed` passes every one."""
        addresses = tuple(addresses)
        if not addresses:
            raise ConnectorUrlRefusedError("A connector host resolves to no address.")
        for address in addresses:
            if not sync_answer(self.address_allowed(address)):
                raise ConnectorUrlRefusedError(
                    f"A connector may not reach {address}: it is not a public address."
                )

    def address_allowed(self, address: IPv4Address | IPv6Address) -> bool:
        """Whether a connector may reach `address`: never metadata, else global or allowed."""
        written, address = address, _reached(address)
        if address in METADATA_ADDRESSES:
            return False
        if any(address in net or written in net for net in self.allowed_networks):
            return True
        site_local = isinstance(address, IPv6Address) and address.is_site_local
        return address.is_global and not address.is_multicast and not site_local


def _reached(address: IPv4Address | IPv6Address) -> IPv4Address | IPv6Address:
    """The IPv4 address an IPv6 one carries (mapped, NAT64, SIIT, compatible), else itself."""
    if isinstance(address, IPv4Address):
        return address
    if address.ipv4_mapped is not None:
        return address.ipv4_mapped
    if any(address in network for network in _EMBEDS_IPV4):
        return IPv4Address(int(address) & 0xFFFFFFFF)
    return address
