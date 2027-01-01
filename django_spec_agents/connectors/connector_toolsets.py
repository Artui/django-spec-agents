from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass, replace
from typing import Any
from urllib.parse import urlsplit

from asgiref.sync import sync_to_async
from django.http import HttpRequest
from pydantic_ai import RunContext
from pydantic_ai.toolsets import AbstractToolset

from django_spec_agents.connectors.abstract_connector import AbstractConnector
from django_spec_agents.connectors.connector_auth import IMPERSONATED, connector_auth
from django_spec_agents.connectors.connector_credential import connector_credential
from django_spec_agents.connectors.connector_not_connected_error import ConnectorNotConnectedError
from django_spec_agents.connectors.connector_prefix import connector_prefix
from django_spec_agents.connectors.connector_server_toolset import connector_server_toolset
from django_spec_agents.connectors.connector_toolset import ConnectorToolset
from django_spec_agents.connectors.connector_unavailable_reason import (
    connector_unavailable_reason,
)
from django_spec_agents.connectors.credential_user import credential_user
from django_spec_agents.connectors.recheck_call import recheck_call
from django_spec_agents.connectors.types.connector_call_answer import ConnectorCallAnswer
from django_spec_agents.connectors.types.connector_policy import ConnectorPolicy
from django_spec_agents.connectors.types.credential_holder import CredentialHolder
from django_spec_agents.connectors.types.credential_store import CredentialStore
from django_spec_agents.connectors.utils import (
    ClientOwningToolset,
    server_toolset_and_client,
    stored_tool_can_always_allow,
)
from django_spec_agents.utils import (
    acting_agent,
    is_impersonation,
    sync_answer,
)

_NOT_CONNECTED = "the user has not connected it; they connect it with Connect"
_NOT_CONNECTED_AGENT = "the agent acting here holds no credential for it"
_NO_REQUESTER = "it connects as the person who asks, and no one asked for this run"
_SIGNED_OUT = "it is no longer connected"
_NOT_CONNECTED_SHARED = "no one has connected this shared connector; an editor connects it"


def connector_toolsets(
    policy: ConnectorPolicy[Any],
    request: HttpRequest,
    store: CredentialStore,
    *,
    claimed: Collection[str],
) -> list[AbstractToolset[Any]]:
    """One [`ConnectorToolset`][django_spec_agents.connectors.ConnectorToolset] per enabled
    connector the caller sees, each run connecting as its user. One the policy's optional
    `unavailable_reason` gives a reason for is left out, as a disabled one is.

    Each wraps the `MCPToolset` that `connector_server_toolset` builds, as a view route's
    does, whose id is `connector-<pk>`, never derived from the URL. Each run resolves its
    credential once with `connector_credential`: what `store` holds for the run's
    `ctx.deps.user`, or for `None` on a `shared_credential` connector, a token pair refreshed
    and saved back first, so every run opens its own session. A run as a named agent asks for
    whom the connector's `credential_holder()` names, and leaves out one that connects as the
    requester when no one asked. A run logged in as somebody else, whose deps' `principal` is
    the kernel's `Impersonating`, leaves out every connector and asks `store` nothing. With
    none, a per-member connector makes no connection and leaves the run as `"not_connected"`; a
    shared one connects with none, as a public server needs. Each run connects on a client of its
    own, whose transport refuses an address the model's `url_policy` refuses at connect time,
    closed when the run's toolset exits, a failed connect or a cancelled run included.
    Server instructions are left out.

    A server tool is offered as `<prefix>__<name>` only when the connector allows it, its
    name and schema hash are in the approved snapshot, the offered name fits
    `^[a-zA-Z0-9_-]{1,64}$`, and no name in `claimed` (every tool name the host already
    offers) has it. The prefix is the connector's name, lowercased, every run of other
    characters an underscore, at most 24 characters (`connector` when nothing is left), with
    `_<pk>` added while an earlier-saved connector of this call holds it, so the order
    `policy.visible` lists them in never changes a prefix. Every offered tool asks for
    approval on every call, unless its name is in the connector's always-allowed tools, both
    `policy.can_write` and `policy.can_always_allow` admit it for this request (a policy with
    `can_always_allow_tool` is asked that instead, by the stored entry), and it was
    approved as writing or is still said to only read. Before each
    call the row is read again, and the policy and `store` are asked again: a connector turned
    off, removed, hidden from the caller, given a reason or signed out of refuses the call, and an
    always-allow that no longer stands asks. A policy may answer its part in one method,
    `recheck_call`, see
    [`ConnectorPolicy`][django_spec_agents.connectors.ConnectorPolicy]. Needs the
    `[connectors]` extra; call it per request.
    """
    enabled = [connector for connector in policy.visible(request) if connector.enabled]
    if any(connector.pk is None for connector in enabled):
        raise ValueError("A connector is saved before it reaches a run.")
    enabled = [c for c in enabled if connector_unavailable_reason(policy, request, c) is None]
    prefixes: dict[int, str] = {}
    for connector in sorted(enabled, key=lambda c: c.pk):
        prefixes[connector.pk] = connector_prefix(connector, set(prefixes.values()))
    toolsets: list[AbstractToolset[Any]] = []
    for connector in enabled:
        prefix = prefixes[connector.pk]
        writes = sync_answer(policy.can_write(request, connector))
        always = connector.get_always_allowed_tools() if writes else ()
        toolsets.append(
            _RunToolset(
                connector_server_toolset(connector, connector_auth(connector, store)),
                connector_id=str(connector.pk),
                prefix=prefix,
                host=urlsplit(connector.url).hostname or "",
                allowed=connector.get_allowed_tools(),
                approved=frozenset(connector.get_approved_tools()),
                always_allowed=frozenset(
                    name
                    for name in always
                    if stored_tool_can_always_allow(policy, request, connector, name)
                ),
                claimed=frozenset(claimed),
                limits=type(connector).connector_limits(),
                connector=connector,
                store=store,
                policy=policy,
                request=request,
            )
        )
    return toolsets


@dataclass(kw_only=True)
class _RunToolset(ClientOwningToolset):
    connector: AbstractConnector
    store: CredentialStore
    policy: ConnectorPolicy[Any]
    request: HttpRequest
    signed_in: bool = False

    async def for_run(self, ctx: RunContext[Any]) -> ConnectorToolset:
        """The run's copy: its credential resolved once, then a client of its own that it closes."""
        if is_impersonation(getattr(ctx.deps, "principal", None)):
            refused = replace(self)
            refused._unconnected(IMPERSONATED)
            return refused
        try:
            _, agent = acting_agent(ctx.deps) or (None, None)
            credential = await connector_credential(
                self.connector, self.store, ctx.deps.user, agent=agent
            )
        except ConnectorNotConnectedError:
            unasked = replace(self)
            unasked._unconnected(_NO_REQUESTER)
            return unasked
        except Exception as error:
            unreachable = replace(self)
            unreachable._left(error, during="resolving its credential")
            return unreachable
        holder = self.connector.credential_holder()
        if credential is None and holder is not CredentialHolder.SHARED:
            unconnected = replace(self)
            by_agent = agent is not None and holder is CredentialHolder.AGENT
            unconnected._unconnected(_NOT_CONNECTED_AGENT if by_agent else _NOT_CONNECTED)
            return unconnected
        server, client = server_toolset_and_client(self.connector, credential)
        run = replace(self, wrapped=server, client=client, signed_in=credential is not None)
        if credential is None:
            run._keyless = _NOT_CONNECTED_SHARED
        return run

    async def _recheck(
        self, server_name: str, ctx: RunContext[Any]
    ) -> tuple[ConnectorCallAnswer, str]:
        """The policy's part off the event loop, then the store's, which refreshes no token."""
        answer, reason = await sync_to_async(recheck_call, thread_sensitive=True)(
            self.policy, self.request, self.connector, server_name
        )
        if answer is not ConnectorCallAnswer.REFUSE and self.signed_in:
            _, agent = acting_agent(ctx.deps) or (None, None)
            held = credential_user(self.connector, ctx.deps.user, agent=agent)
            if await self.store.get(self.connector, held) is None:
                return ConnectorCallAnswer.REFUSE, _SIGNED_OUT
        return answer, reason
