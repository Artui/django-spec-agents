from __future__ import annotations

from ipaddress import ip_address, ip_network

import pytest

from django_spec_agents.connectors import ConnectorUrlRefusedError, UrlPolicy

REFUSED = [
    "127.0.0.1",
    "0.0.0.0",
    "10.1.2.3",
    "172.16.0.1",
    "192.168.1.1",
    "169.254.169.254",
    "169.254.170.2",
    "100.64.0.1",
    "100.100.100.200",
    "168.63.129.16",
    "224.0.0.1",
    "ff02::1",
    "::1",
    "::",
    "fe80::1",
    "fc00::1",
    "fd00:ec2::254",
    "::ffff:127.0.0.1",
    "::ffff:10.0.0.1",
    "::ffff:168.63.129.16",
    "64:ff9b::7f00:1",
    "64:ff9b::a9fe:a9fe",
    "64:ff9b::a00:7",
    "::7f00:1",
    "::ffff:0:7f00:1",
    "::ffff:0:a9fe:a9fe",
    "2002:7f00:1::",
    "fec0::1",
]


@pytest.mark.parametrize("address", REFUSED)
def test_a_loopback_private_link_local_or_metadata_address_is_refused(address: str) -> None:
    assert not UrlPolicy().address_allowed(ip_address(address))


@pytest.mark.parametrize(
    "address", ["93.184.216.34", "2606:4700::1111", "::ffff:93.184.216.34", "64:ff9b::5db8:d822"]
)
def test_a_global_address_is_allowed(address: str) -> None:
    assert UrlPolicy().address_allowed(ip_address(address))


def test_allowed_networks_widen_the_policy_but_never_to_metadata() -> None:
    policy = UrlPolicy(allowed_networks=(ip_network("10.0.0.0/8"), ip_network("169.254.0.0/16")))

    assert policy.address_allowed(ip_address("10.1.2.3"))
    assert policy.address_allowed(ip_address("169.254.1.1"))
    assert not policy.address_allowed(ip_address("169.254.169.254"))
    assert not policy.address_allowed(ip_address("192.168.1.1"))


@pytest.mark.parametrize(
    ("network", "address"),
    [("::1/128", "::1"), ("64:ff9b::/96", "64:ff9b::a00:1"), ("10.0.0.0/8", "::ffff:10.0.0.1")],
)
def test_allowed_networks_match_an_ipv6_address_as_written_or_as_the_ipv4_it_carries(
    network: str, address: str
) -> None:
    assert UrlPolicy(allowed_networks=(ip_network(network),)).address_allowed(ip_address(address))


@pytest.mark.parametrize(
    ("url", "message"),
    [
        ("http://mcp.example.com/", "must use https, not http"),
        ("mcp.example.com/mcp", "not no scheme"),
        ("https://user:pw@mcp.example.com/", "carries no credentials"),
        ("https://token@mcp.example.com/", "carries no credentials"),
        ("https://mcp.example.com:99999/", "bad port"),
        ("https:///mcp", "names a host"),
    ],
)
def test_the_form_is_refused_before_any_lookup(url: str, message: str) -> None:
    with pytest.raises(ConnectorUrlRefusedError, match=message):
        UrlPolicy().check_form(url)


def test_the_form_yields_the_host_and_the_default_or_given_port() -> None:
    wide = UrlPolicy(schemes=frozenset({"https", "http"}))

    assert UrlPolicy().check_form("https://MCP.example.com/mcp") == ("mcp.example.com", 443)
    assert wide.check_form("http://mcp.example.com/") == ("mcp.example.com", 80)
    assert UrlPolicy().check_form("https://[2606:4700::1111]:8443/") == ("2606:4700::1111", 8443)


def test_an_address_resolves_to_itself_and_a_name_through_the_resolver() -> None:
    assert UrlPolicy().resolve("93.184.216.34", 443) == (ip_address("93.184.216.34"),)
    assert ip_address("127.0.0.1") in UrlPolicy().resolve("localhost", 443)


def test_a_url_whose_name_resolves_to_loopback_is_refused() -> None:
    with pytest.raises(ConnectorUrlRefusedError, match="may not reach"):
        UrlPolicy().check_url("https://localhost/mcp")


def test_a_name_that_does_not_resolve_is_refused() -> None:
    with pytest.raises(ConnectorUrlRefusedError, match="does not resolve"):
        UrlPolicy().check_url("https://connector.invalid/mcp")


def test_no_address_is_refused() -> None:
    with pytest.raises(ConnectorUrlRefusedError, match="no address"):
        UrlPolicy().check_addresses(())


def test_a_global_address_url_passes() -> None:
    UrlPolicy().check_url("https://93.184.216.34/mcp")
