from __future__ import annotations

import asyncio
from collections.abc import Callable

import httpx2

from django_spec_agents.connectors.url_policy import UrlPolicy


class GuardedTransport(httpx2.AsyncBaseTransport):
    """Sends each request to an address `url_policy` allows, resolved and checked per request.

    The request goes to the checked address under its own name (`Host`, TLS), through a
    transport of that name's own, so a name that rebinds after the check cannot move it.
    """

    def __init__(
        self,
        url_policy: UrlPolicy,
        transport_factory: Callable[[], httpx2.AsyncBaseTransport] | None = None,
    ) -> None:
        self._url_policy = url_policy
        self._transport_factory = transport_factory or _plain_transport
        self._transports: dict[str, httpx2.AsyncBaseTransport] = {}

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        """Check the URL and every address of its host, then send a copy to the first one."""
        host, port = self._url_policy.check_form(str(request.url))
        addresses = await asyncio.to_thread(self._url_policy.resolve, host, port)
        self._url_policy.check_addresses(addresses)
        pinned = httpx2.Request(
            request.method,
            request.url.copy_with(host=str(addresses[0])),
            headers=request.headers,
            stream=request.stream,
            extensions={**request.extensions, "sni_hostname": host},
        )
        if host not in self._transports:
            self._transports[host] = self._transport_factory()
        return await self._transports[host].handle_async_request(pinned)

    async def aclose(self) -> None:
        """Close every transport the checked requests went through."""
        for transport in self._transports.values():
            await transport.aclose()


def _plain_transport() -> httpx2.AsyncBaseTransport:
    return httpx2.AsyncHTTPTransport(trust_env=False)
