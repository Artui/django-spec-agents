# Connectors

A connector is a remote MCP server that a user connects to their agent, such as a
ticket tracker or a search index they hold an account on. The package gives you the
model's fields, a policy protocol, two protocols for credentials, a URL policy, and a
function that turns a caller's connectors into one toolset each. You bring the concrete
model, its tenant relation, its migration, the policy, where credentials live and how a
user authorizes. No concrete connector model, credential store or OAuth client ships.

Install the extra, which brings pydantic-ai's `MCPToolset` and the MCP client:

```bash
pip install "django-spec-agents[connectors]"
```

This release stores the connector and connects it for a run. It does not gate the
connector's tools yet: the allow-list, the approved snapshot and "always allow" are
stored, and nothing reads them. Until the trust wrapping lands, offer a connector's
tools only behind your own approval.

## The model

Subclass `AbstractConnector` and add whatever scopes a connector in your project:

```python
from django.conf import settings
from django.db import models
from django.db.models import Q

from django_spec_agents.connectors import AbstractConnector, ConnectorPolicy


class Connector(AbstractConnector):
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.CASCADE
    )

    @classmethod
    def connector_policy(cls) -> ConnectorPolicy["Connector"]:
        return PersonalAndTeamPolicy()


class PersonalAndTeamPolicy:
    def visible(self, request):
        return Connector.objects.filter(Q(owner=request.user) | Q(owner=None))

    def can_write(self, request, connector):
        if connector.owner_id is None:
            return request.user.is_staff
        return connector.owner_id == request.user.pk

    def new_connector(self, request):
        return Connector(owner=None if request.user.is_staff else request.user)

    def can_always_allow(self, request, connector, tool_name):
        return False
```

`AbstractConnector` holds the fields every consumer needs, and no credential:

| Field | Meaning |
| --- | --- |
| `name` | What the user calls it, at most 100 characters |
| `url` | The server's MCP endpoint, at most 2048 characters, checked by the URL policy |
| `enabled` | Off means no run connects it |
| `allowed_tools` | The tool names a run may offer; `null` allows none, not all |
| `approved_tools` | The snapshot the user approved: each tool's name and `tool_schema_hash` |
| `always_allowed_tools` | The tool names the user chose to always allow, empty by default |
| `created_by`, `created_at`, `updated_at` | Who connected it, and when |

Personal and team connectors are a policy answer, not a field: the policy above shows a
member their own connectors and the team's, and only staff write team ones.
`can_always_allow` answers whether a request may store "always allow" for a tool. The
default answer to every call is to ask.

Add `"django_spec_agents"` to `INSTALLED_APPS` and its system check refuses an
installed connector model whose `connector_policy()` returns `None`
(`django_spec_agents.E003`), as it does for skills and routines.

## Where a connector may point

`UrlPolicy` is the one default that ships, because it is a safety default. A connector
URL must be https, carry no userinfo, and resolve only to global addresses: loopback,
private, link-local, shared (CGNAT), multicast and cloud metadata addresses are refused,
including when IPv6 carries them (IPv4-mapped, NAT64, SIIT, IPv4-compatible).

The check runs twice. `save()` checks a new or changed URL, and `clean()` reports the
same refusal as a form error on `url`. Each connect checks again, because a name that
resolved to a public address on save can resolve to `127.0.0.1` an hour later. The
client a connector runs through resolves the host on every request, checks every
address, and sends the request to the address it checked, under the original name for
the `Host` header and TLS, through a connection pool of that name's own. It stores no
cookie and reads no proxy from the environment. The client follows no redirect itself;
the MCP client follows a same-origin one, and that hop is checked again like any other.

To widen it, override `url_policy()` on your model:

```python
from ipaddress import ip_network

from django_spec_agents.connectors import UrlPolicy


class Connector(AbstractConnector):
    @classmethod
    def url_policy(cls) -> UrlPolicy:
        return UrlPolicy(allowed_networks=(ip_network("10.20.0.0/16"),))
```

A metadata address stays refused whatever `allowed_networks` holds.

## Credentials

A credential is what pydantic-ai's `MCPToolset` takes as `auth`: a bearer token string
or an `httpx2.Auth`. Implement `CredentialStore` to keep them:

```python
class EncryptedStore:
    async def get(self, connector, user):
        """The credential to connect as `user`, refreshed when it is near expiry."""

    async def save(self, connector, user, credential): ...

    async def revoke(self, connector, user): ...
```

Refreshing a token is the store's job, inside `get`. `AuthorizationFlow` is the other
half: `begin(request, connector)` returns the URL to send the user to, or `None` when the
credential is a form field, and `complete(request, connector)` returns the credential
for the store to save. An OAuth flow over the MCP authorization spec (discovery, dynamic
client registration, PKCE) is yours to build on these.

## Connecting a run

`connector_toolsets(policy, request, store)` returns one `MCPToolset` per enabled
connector the caller sees. Call it per request, where you build the run's toolsets:

```python
from django_spec_agents.connectors import connector_toolsets

toolsets = connector_toolsets(Connector.connector_policy(), request, store)
```

Each toolset:

- has the id `connector-<pk>`, never one derived from the URL, so renaming a host does
  not change it and two connectors on one host do not collide;
- asks `store.get(connector, ctx.deps.user)` at the start of each run, so every run
  opens its own MCP session with its own user's credential; a `None` credential
  connects with none, which is what a public server needs;
- connects through the guarded client above, one client per connector;
- leaves the server's instructions out of the agent's.

pydantic-ai never closes a client it is given, so each call's clients close when they
are garbage collected.
