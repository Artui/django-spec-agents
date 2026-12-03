from __future__ import annotations

from typing import Protocol

from django.db import models
from django.http import HttpRequest

from django_spec_agents.connectors.types.credential import Credential


class AuthorizationFlow(Protocol):
    """How a user authorizes a connector (OAuth, a pasted token); never a shipped default.

    Every request it makes (discovery, registration, the token) goes through
    `connector_http_client(type(connector).url_policy())`, so the connector's guard bounds it.
    """

    async def begin(self, request: HttpRequest, connector: models.Model) -> str | None:
        """The URL to redirect the user to, or `None` when the credential is a form field."""
        ...

    async def complete(self, request: HttpRequest, connector: models.Model) -> Credential:
        """The credential the callback (or the form) in `request` yields, for the store to save."""
        ...
