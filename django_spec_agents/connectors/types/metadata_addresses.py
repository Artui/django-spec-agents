from __future__ import annotations

from ipaddress import IPv4Address, IPv6Address, ip_address

# Cloud instance-metadata endpoints; Azure's is a global address, so `is_global` alone misses it.
METADATA_ADDRESSES: frozenset[IPv4Address | IPv6Address] = frozenset(
    ip_address(address)
    for address in (
        "169.254.169.254",
        "169.254.170.2",
        "168.63.129.16",
        "100.100.100.200",
        "fd00:ec2::254",
    )
)
