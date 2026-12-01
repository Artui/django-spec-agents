from __future__ import annotations

from collections.abc import Callable
from http.cookiejar import CookieJar, DefaultCookiePolicy

import httpx2

from django_spec_agents.connectors.guarded_transport import GuardedTransport
from django_spec_agents.connectors.url_policy import UrlPolicy


class _NoCookies(DefaultCookiePolicy):
    """Stores no cookie: every run of a connector shares its client, whoever runs it."""

    def set_ok(self, cookie: object, request: object) -> bool:
        return False


def connector_http_client(
    url_policy: UrlPolicy,
    transport_factory: Callable[[], httpx2.AsyncBaseTransport] | None = None,
) -> httpx2.AsyncClient:
    """A client for one connector: guarded, cookieless, no proxy from the env, no own redirects."""
    return httpx2.AsyncClient(
        transport=GuardedTransport(url_policy, transport_factory),
        cookies=CookieJar(policy=_NoCookies()),
        trust_env=False,
        follow_redirects=False,
        timeout=httpx2.Timeout(30.0, read=300.0),
    )
