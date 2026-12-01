from __future__ import annotations

import asyncio

import httpx2

from django_spec_agents.connectors.url_policy import UrlPolicy


class GuardedTransport(httpx2.AsyncBaseTransport):
    """Sends each request to an address `url_policy` allows, resolved once and pinned.

    The host is resolved and checked per request, and the request goes to the checked
    address itself, so a name that rebinds after the check cannot redirect the connect.
    """

    def __init__(
        self, url_policy: UrlPolicy, transport: httpx2.AsyncBaseTransport | None = None
    ) -> None:
        self._url_policy = url_policy
        self._transport = transport or httpx2.AsyncHTTPTransport(trust_env=False)

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        """Check the URL and every address of its host, then send to the first address."""
        host, port = self._url_policy.check_form(str(request.url))
        addresses = await asyncio.to_thread(self._url_policy.resolve, host, port)
        self._url_policy.check_addresses(addresses)
        request.url = request.url.copy_with(host=str(addresses[0]))
        request.extensions = {**request.extensions, "sni_hostname": host}
        return await self._transport.handle_async_request(request)

    async def aclose(self) -> None:
        """Close the transport the checked requests go through."""
        await self._transport.aclose()
