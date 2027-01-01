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

A run is offered only server tools that the connector allows and the user approved, and
a tool that changed since its approval is left out: see
[What a run is offered](#what-a-run-is-offered). A run asks the person before each call,
unless the tool is always allowed and your policy admits that for the request: see
[Approval on every call](#approval-on-every-call).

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
| `shared_credential` | On means one credential for everyone, kept under `user=None`; off (the default) means each member's own |
| `allowed_tools` | The tool names a run may offer; `null` allows none, not all |
| `approved_tools` | The snapshot the user approved: each tool's name, `tool_schema_hash` and whether its server said it only reads |
| `always_allowed_tools` | The tool names the user chose to always allow, empty by default |
| `created_by`, `created_at`, `updated_at` | Who connected it, and when |

Personal and team connectors are a policy answer, not a field: the policy above shows a
member their own connectors and the team's, and only staff write team ones.
`can_always_allow` answers whether a caller who can write the connector may store "always
allow" for a tool and have it honoured. It and `can_write` are sync: an awaitable from either, as
an `async def` returns, is never a yes in a run. The default answer to every call is to ask. To answer by
what the tool is and not by its name, see [Always allow for some tools
only](#always-allow-for-some-tools-only).

Add `"django_spec_agents"` to `INSTALLED_APPS` and its system checks refuse an installed
connector model:

| Id | When |
| --- | --- |
| `django_spec_agents.E003` | An installed `AbstractConnector` subclass's `connector_policy()` returns `None`, which is `AbstractConnector`'s default |
| `django_spec_agents.E010` | An `AbstractConnector` subclass is installed and the `[connectors]` extra cannot be imported |

The second one matters because `django_spec_agents.connectors` itself imports without the
extra. A process that skips system checks, as an ASGI or WSGI server does, starts without it
and then fails with an `ImportError` in the run of everyone who sees an enabled connector. Run
`manage.py check` when you deploy.

## Where a connector may point

`UrlPolicy` is the one default that ships, because it is a safety default. A connector
URL must be https, carry no userinfo, and resolve only to global addresses: loopback,
private, link-local, shared (CGNAT), multicast and cloud metadata addresses are refused,
including when IPv6 carries them (IPv4-mapped, NAT64, SIIT, IPv4-compatible).

The check runs twice. `save()` checks the URL of a new connector, and `clean()` reports the
same refusal as a form error on `url`; a saved one [keeps its URL](#moving-a-connector-to-another-url).
Each connect checks again, because a name that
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

A credential is a bearer token string, an `httpx2.Auth`, or a `TokenPair`: an access
token with its refresh token and expiry. Implement `CredentialStore` to keep them:

```python
class EncryptedStore:
    async def get(self, connector, user):
        """The credential to connect as `user`, as it was saved."""

    async def save(self, connector, user, credential): ...

    async def revoke(self, connector, user): ...

    async def revoke_all(self, connector): ...
```

`user` is `None` for a connector's shared credential (below). A store that returns a
string or an `httpx2.Auth` connects with it as it is; refreshing one stays the store's
job, inside `get`.

### A token pair refreshes itself

A store that holds an OAuth token pair returns a `TokenPair`, and the library refreshes
it. Subclass it with what the refresh grant needs and implement `refresh(client)`. For
an OAuth grant on an MCP server, such a subclass is:

```python
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from django_spec_agents.connectors import TokenPair


@dataclass(kw_only=True)
class OAuthCredential(TokenPair):
    token_endpoint: str
    client_id: str
    resource: str
    client_secret: str | None = None

    async def refresh(self, client):
        data = {
            "grant_type": "refresh_token",
            "refresh_token": self.refresh_token,
            "client_id": self.client_id,
            "resource": self.resource,
        }
        if self.client_secret is not None:
            data["client_secret"] = self.client_secret
        answer = await client.post(self.token_endpoint, data=data)
        answer.raise_for_status()
        body = answer.json()
        lifetime = body.get("expires_in")
        expires_at = None if lifetime is None else datetime.now(UTC) + timedelta(seconds=lifetime)
        return OAuthCredential(
            access_token=body["access_token"],
            refresh_token=body.get("refresh_token", self.refresh_token),
            expires_at=expires_at,
            token_endpoint=self.token_endpoint,
            client_id=self.client_id,
            resource=self.resource,
            client_secret=self.client_secret,
        )
```

`resource` is the MCP server's URL, which the MCP authorization spec asks every token
request to name (RFC 8707). A confidential client sends its secret in the body here;
one registered for `client_secret_basic` sends it as HTTP basic auth instead.

`TokenPair`'s fields (`access_token`, `refresh_token`, `expires_at`, a timezone-aware
`datetime` or `None`) are keyword-only, so a subclass may add required fields. At the
start of each run, `connector_auth(connector, store)`, the `MCPToolset`'s `auth`, asks
the store for the run's user's credential through `connector_credential(connector,
store, user)`, which a route with a request and no run calls itself:

- a pair with no expiry or no refresh token, or more than a minute from `expires_at`,
  connects with its `access_token`;
- a pair within a minute of `expires_at` calls `refresh` with the connector's guarded
  client, then asks the store once more:
    - the same tokens are still there: the new pair is saved through
      `store.save(connector, user, new_pair)` under `credential_user(connector, user)`,
      and the run connects with its access token;
    - another credential is there, from a new sign-in or another run's refresh: it is kept
      and used, and the new pair is dropped;
    - nothing is there, because the person signed out or the connector was deleted: nothing
      is saved and the answer is `None`, as for a person who never signed in;
- when `refresh` raises, the store is asked once more: a credential another run saved
  meanwhile (it rotated the refresh token first) is used, otherwise the error leaves
  the connector out of the run, as any connector that cannot connect does.

`MCPToolset` never sees the pair, only its access token. A `TokenPair` that is due and
does not implement `refresh` raises `NotImplementedError`.

Two things are left to the store:

- **The last moment before the save.** `CredentialStore` has no compare-and-swap, so a
  sign-out, a sign-in or another refresh that lands between the second look and
  `store.save` is still overwritten. `save` is not told which pair the new one replaces,
  so it cannot tell either. A store that must close this refreshes inside its own `get`,
  replaces the row only if it still holds what was read, and returns the access token
  rather than the pair. The gallery's store does that.
- **A dropped pair is not revoked.** The authorization server issued it, and `revoke` only
  knew the pair before it. After a sign-out during a refresh, the new tokens are held
  nowhere here but can stay valid upstream until they expire, unless the server ends the
  whole grant when one of its tokens is revoked. A `store.get` or `store.save` that raises
  after the refresh drops the new pair too, and where refresh tokens rotate the person has
  to sign in again.

### Authorizing

`AuthorizationFlow` is the other half: `begin(request, connector)` returns the URL to
send the user to, or `None` when the credential is a form field, and
`complete(request, connector)` returns the credential for the store to save, a
`TokenPair` for an OAuth grant. An OAuth flow over the MCP authorization spec
(discovery, dynamic client registration, PKCE) is yours to build on these.

**Every request a flow makes goes through `connector_http_client`.** Discovery, client
registration and the token exchange reach addresses the connector's URL names, so they
take the same outbound bounds and SSRF guard as the connector itself: build the client
from the connector's model, and close it when the flow is done. A refresh is bounded the
same way, since the library passes `refresh` that client.

```python
from django_spec_agents.connectors import connector_http_client


class McpOAuthFlow:
    async def begin(self, request, connector):
        async with connector_http_client(type(connector).url_policy()) as client:
            metadata = await discover(client, connector.url)
            registration = await register(client, metadata)
        return authorize_url(request, metadata, registration)

    async def complete(self, request, connector):
        async with connector_http_client(type(connector).url_policy()) as client:
            return await exchange_code(client, request)
```

### One credential for everyone

By default each member connects with their own account, so a call acts as that person.
A connector with `shared_credential` set has one credential instead, the connector's,
such as a company-owned API key: the store keeps it under `user=None`, and every run of
every member connects with it. `credential_user(connector, user)` is the one place that
rule lives, returning `None` for a shared connector and `user` otherwise; the resolver
calls it, and so should every store call a host makes (authorize, sign out, an editor's
test). Who may set the flag is your policy's `can_write`, which sees the unsaved
connector with the flag already set. The flag does not change
[when a call asks for approval](#approval-on-every-call). The field is new in 0.33.0, so a
concrete model needs a migration.

### Whose credential

`credential_holder()` on your model answers with a `CredentialHolder`. As shipped it follows
the flag, `SHARED` when `shared_credential` is set and `REQUESTER` otherwise. Override it when
[named agents](named-agents.md) use the connector; whether you read a field of your own or a
setting there is up to you:

| `CredentialHolder` | In a named agent's run | In any other run |
| --- | --- | --- |
| `REQUESTER` | the person's it works for; refused when there is none | the user's |
| `AGENT` | the agent's own, kept in the store under its principal | the user's |
| `SHARED` | the connector's, kept under `user=None` | the same |

```python
def credential_holder(self):
    return CredentialHolder.AGENT if self.held_by_agent else super().credential_holder()
```

`credential_user(connector, user, agent=principal)` applies it, and raises
`ConnectorNotConnectedError` for the refused case. With `AGENT`, your `CredentialStore` is
asked for the principal your identity resolver returned. Key its rows on the model and the pk
together, for example `f"{holder._meta.label}:{holder.pk}"`, where `holder` is the `user` the
store is given. An agent's principal and a user can have the same pk, so a bare pk hands one
holder another's credential, and a refresh overwrites it. A [view](#views) is always the
viewer's own: it never uses a credential an agent holds.

An [impersonated run](impersonation.md) uses no connector, whoever holds the credential.

## Removing a connector

`delete_connector(connector, store)` is how a connector leaves: it calls
`store.revoke_all(connector)`, which forgets every credential for it, the caller's, every
other member's of a team connector, and the shared one kept under `user=None`, then
deletes the row. A revoke
that raises leaves the row in place, so no credential outlives its connector unnoticed.
`revoke(connector, user)` stays for one user disconnecting a connector that stays.

A queryset delete or a cascade from the connector's tenant does not go through
`delete_connector`, so it revokes nothing: clean up those credentials in your own
delete path.

## Moving a connector to another URL

A saved connector keeps its `url` and its `shared_credential`: `save()` raises a
`ValidationError` when either changed, and `clean()` reports it on the field, so a Django
admin form shows it. Members' stored credentials and approved tools belong to the server
they were given for, and would go to the new one with the row. The model cannot clear the
credentials itself, since it does not hold your `CredentialStore`. The usual way is to
remove the connector with `delete_connector` and add it again.

To move one on purpose and keep its row, write the fields with a queryset update, which
does not go through `save()` (nor does `bulk_update`), and clear what belonged to the old server:

```python
async def move_connector(connector, store, url):
    type(connector).url_policy().check_url(url)  # an update does not check it; resolves DNS
    row = type(connector).objects.filter(pk=connector.pk)
    await row.aupdate(
        url=url,
        enabled=False,
        allowed_tools=None,
        approved_tools=[],
        always_allowed_tools=[],
    )
    await store.revoke_all(connector)
```

- **Disable it in the same update**, so no run sends an old credential to the new server.
  If the revoke raises, the connector stays off.
- **Revoke every credential** with `revoke_all`: each member's, a named agent's and the
  shared one. A run or a sign-in that began before the move can still save one afterwards,
  so call `revoke_all` again once those have ended, before you enable the connector.
- **Move it while nobody edits it.** `save()` checks the stored row and then writes without a
  lock, so a full save that passed its check just before the move can write the old URL, the
  old tool lists and `enabled` back. Read the row again before you enable it.
- **Clear all three tool lists.** An approval was for the old server's tools.
- **Drop what your `AuthorizationFlow` keeps** for the old server, such as a client
  registration or a sign-in under way.

Then sign in, approve the tools and enable it. A change of `shared_credential` takes the
same steps, with that field in the update: a credential saved under one setting is not
used under the other, but it stays in the store until you revoke it.

## Connecting a run

`connector_toolsets(policy, request, store, claimed=...)` returns one `ConnectorToolset`
per enabled connector the caller sees and [may use](#a-connector-that-may-not-be-used), each wrapping an `MCPToolset`. Call it per
request, where you build the run's toolsets, and pass as `claimed` every tool name the
run already offers (the registry, the `[mcp]` bridge, specs, attachments):

```python
from django_spec_agents.connectors import connector_toolsets

toolsets = connector_toolsets(
    Connector.connector_policy(), request, store, claimed=names_the_host_offers
)
```

Each toolset:

- has the id `connector-<pk>`, never one derived from the URL, so renaming a host does
  not change it and two connectors on one host do not collide;
- resolves its credential once at the start of each run with `connector_credential`,
  which asks `store.get` under `credential_user(connector, ctx.deps.user)`, or the named agent's principal when it
  holds the credential, and refreshes
  a token pair first, so every run opens its own MCP session with its own user's
  credential;
- with no credential, connects only when it is `shared_credential`, with none, which is
  what a public server needs: a per-member connector the member has not connected sends
  the server nothing and leaves the run, as a view load does (see [Views](#views)). A
  public server reached through a per-member connector needs `shared_credential` set;
- is a template built by `connector_server_toolset(connector, auth)` that never connects;
- connects each run through a copy on a guarded client of that run's own, which the run's
  toolset closes when the run exits it, after a failed connect or a cancelled run too;
- leaves the server's instructions out of the agent's.

**A connector that cannot connect leaves the run, not the run with it.** When the server
refuses the connection (it answers 401 to a user who has not signed in, or is down), its
address is refused at connect time, the store raises giving its credential, or listing
its tools fails, the run goes on with
every other toolset. The model is told that connector's approved tools exist but are
unavailable, and why; nothing the server sent reaches the model. The run's copy of the
toolset says which in `left`, final once its tools are listed:

| `left` | When | The model is told |
| --- | --- | --- |
| `"not_connected"` | a per-member connector whose member holds no credential (no request is sent) | the user has not connected it; they connect it with Connect |
| `"not_connected"` | one the acting named agent holds, with no credential kept for it (no request is sent) | the agent acting here holds no credential for it |
| `"not_connected"` | one that connects as the requester, in a named agent's run no one asked for (the store is not asked) | it connects as the person who asks, and no one asked for this run |
| `"not_connected"` | any connector, in an [impersonated run](impersonation.md) (the store is not asked, and no request is sent) | nobody's connector is used in a run logged in as somebody else |
| `"not_connected"` | a `shared_credential` connector with no key whose connect or listing fails | no one has connected this shared connector; an editor connects it |
| `"unreachable"` | any other failure, a token refresh that raised included | its server could not be reached, or it is not signed in; the user, or an editor of a shared connector, connects it |
| `None` | it connected and listed its tools | |

The class comes from the credential resolved once for the run, never a second store read.
A failure is logged as a warning on `django_spec_agents.connectors.connector_toolset`,
with the connector's id and host and [what was raised](#what-is-written-about-a-failure); a
member who has not connected, at info. A cancelled run stays cancelled. A connector's tools
are listed once per run.

**A server that dies later does not end the run either.** The model may retry a call it leaves
unanswered while the tool has a retry left, and then the [tool failure
policy](policy.md#what-a-raising-tool-costs) hands it a failed result. The session then fails
again as it closes, and that is logged as a warning on the same logger, never raised. An error the
run was already raising is the one you see, and a cancellation still ends the run. The toolset of a
[view](#views) closes the same way.

pydantic-ai's `MCPToolset` never closes a client it is given, so the library closes each
one it builds: a run's when the run's toolset exits, a view load's when its toolset exits.
A toolset you build yourself with `connector_server_toolset` takes `http_client=`: pass
one from `connector_http_client(type(connector).url_policy())` and close it when you are
done, as `async with` does. Without one it gets a client that nothing closes.

### A connector that may not be used

Your company may not have approved a service, or may have turned connectors off, and a person who
sees the connector should be told so. Add one optional method to your policy, `unavailable_reason`,
which returns your own text, or `None` when the connector may be used:

```python
class PersonalAndTeamPolicy:
    ...

    def unavailable_reason(self, request, connector):
        company = request.user.company
        if not company.connectors_enabled:
            return "Your company has turned connectors off"
        if not company.approved_services.filter(url=connector.url).exists():
            return "This service hasn't been approved"
        return None
```

A connector with a reason is left out of every run, as one that is turned off is. A call to it in a
run already going is refused, and so are its [views](#views). Any text counts, an empty one too, and
only `None` lets the connector be used. Without the method nothing changes.

**The text is for the list of connectors only.** `connector_unavailable_reason(policy, request,
connector)` returns it, or `None`, for a policy with or without the method. Ask it about the rows
`policy.visible` lists and show the text as it is. Never answer with it for a connector the person
cannot see, or they could find out about other people's. The model and the views are told only that
the connector may not be used.

The method is sync, may query, and is asked once per connector when a run is built, then before each
call and each view. If it raises, building the run fails, as it does when `visible` raises.

If your policy wraps another one, pass the method on: return
`connector_unavailable_reason(self.wrapped, request, connector)`. django-ag-ui wraps your
policy and does so from 0.140.0. Before that, the method has no effect there.

## What a run is offered

A server tool reaches the model only when all of these hold:

- the connector's `allowed_tools` names it (`None` allows none);
- its name and `tool_schema_hash` of its description and input schema are in the
  approved snapshot, `approved_tools`;
- its offered name fits `^[a-zA-Z0-9_-]{1,64}$`, the limit model providers share;
- no name in `claimed` is the same.

The offered name is `<prefix>__<tool>`. The prefix is the connector's name, lowercased,
each run of other characters an underscore, cut to 24 characters, `connector` when
nothing is left; two connectors of one call that would share it get `_<pk>` added to
the one saved later (the lower pk keeps the bare prefix, whatever order `visible` lists
them in). `ConnectorToolset.tool_name(server_name)` gives the offered name, and
`snapshot_tool(tool_def)` the snapshot entry for a tool as an `MCPToolset` lists it, so
an editor approves with the same hash a run compares against.

**A tool that changed after approval leaves the run.** When the server renames a tool,
changes its description or changes its input schema, the approved entry no longer
matches, so the tool is not offered and the model is told it exists but is unavailable,
under the same heading the `[mcp]` bridge and `SpecToolset` use, with the reason that it
changed on its server (or is no longer offered) and that the user re-approves it. Only
approved, allowed names are listed there: a name a server advertises is never written
into the instructions. A new server tool nobody approved is left out without a word.

## Approval on every call

Every connector tool asks for approval on every call unless it is always allowed
(below), whatever `ToolGuardConfig` says: the tool guard is off by default and honours a
server's `readOnlyHint`, and a remote server's hints are its own claim. The toolset
offers a tool that must ask as `unapproved`, and refuses again at call time a call that
was not approved, so a capability that rewrites the tool's kind cannot un-gate it.

**"Always allow" is the policy's to permit, and only for writers.** A name in
`always_allowed_tools` runs without asking only when both `policy.can_write(request,
connector)` and `policy.can_always_allow(request, connector, name)` admit the request that
builds the run, and still do [at the call](#what-is-checked-again-before-each-call); the default
is to ask. A member who may use a team connector but not edit
it is asked on every call, whatever an editor chose.

**Unless a tool was approved as writing, its always-allow holds only while it is said to only
read.** `snapshot_tool` records the server's `readOnlyHint` as `ApprovedTool.read_only`, and a
hint the server did not send as `False`. What the approval recorded decides:

| `read_only` in the approval | An always-allowed tool runs unasked |
| --- | --- |
| `True` | while the server's listing in the run says it only reads |
| `None`, nothing recorded | while the server's listing in the run says it only reads |
| `False` | whatever the listing says: the person agreed to a tool that writes |

A listing whose hint is false or gone does not say that a tool only reads. The tool stays offered
and asks on every call. Nothing is written, so it runs unasked again if the server says again that
it only reads, and a later change asks again. It also runs unasked once an editor approves the
tool as it is now and it is still always allowed. The hint only ever adds this question. One that
appears after the approval removes none.

`read_only` is not part of the match, so a changed hint never takes a tool out of a run.
`None` means that the approval is older than the field, or that the code which stored it did not
record the hint. `set_approved_tools` stores such an entry without the field, as it was.

**The hint is recorded only when the host stores what `snapshot_tool` returned.** Code that builds
an `ApprovedTool` itself, from a stored entry or from posted data, must set `read_only`, or the
approval reads as one that recorded nothing, and a tool that writes asks on every call.

**Upgrading with approvals that recorded nothing.** Before 0.75.0 such an always-allow held
whatever the server said. Now each always-allowed tool with such an approval that does not say it
only reads asks after the upgrade. A plain yes writes nothing, so it asks at every call until
someone answers with **Always allow**, or an editor approves the tool again, and a
[routine](routines.md) that uses one waits for a person until then. There is no migration. A host
needs both of these first, and this package cannot require either:

- **django-ag-ui 0.139.0.** An earlier one saves **Always allow** from the approval card without
  the hint, so the tool would go on asking at every call.
- **agents-web-components 0.83.0.** An earlier one does not say which tool was ticked, so a tick
  on a tool already in the always-allow list renews nothing, and the tool asks at every run until
  the connector is saved from the tools screen.

**Who may answer.** Only a person, on the approval card (owner decision). An approval
that carries an `answered_by` mark is refused at call time and the call fails, whoever
left it: a routine's grant (`pin_preapproved_tools` also refuses a connector tool when
the routine is written), an approval reviewer configured for the tool by its name or
`"all"`, or any other capability that grants approvals. A remote server's output can
steer a model, so no model answers for the person. A host whose reviewer answers `"all"`
sees connector tools ask the person regardless.

**The one exception is a saved widget's button that your code runs [on one
click](widgets.md#one-click)** (owner decision). Your code marked the button and the viewer
pressed it, but nobody saw the arguments first. It holds even where the viewer never chose
"always allow". The viewer must still have connected the connector and be allowed to call the
tool.

### Always allow for some tools only

`can_always_allow` is given a tool's name, which does not say what the tool does. To offer "always
allow" for reading tools only, add one optional method to your policy, `can_always_allow_tool`:

```python
class PersonalAndTeamPolicy:
    ...

    def can_always_allow_tool(self, request, connector, tool):
        return tool.read_only is True
```

`tool` is an `ApprovedTool`. A policy with the method is asked it in place of `can_always_allow`,
when a run is built and before each call, so you write one rule. `can_write` is still asked first.
To admit a tool, answer `True` itself: any other answer asks, a truthy one or a coroutine too.
Without the method nothing changes. `can_always_allow` stays part of the protocol, so a policy with
the new method still defines it. Let it return `False`, as the policy at the top of this page does,
so that code which asks only by name asks the person.

- **Test `is True`.** `read_only` is `None` for an approval that is older than the field or did not
  record it. A rule such as `tool.read_only is not False` would let those through.
- **`read_only` is the server's own claim**, its `readOnlyHint`, and nothing checks it. A server can
  say that a tool which writes only reads. When it withdraws the hint, the tool asks again, whatever
  your method answers.
- **In a run, `tool` is the entry stored in `approved_tools`**, read again before each call. A tool
  with no entry asks, and your method is not called. If a name is stored twice, both must be admitted.

`connector_can_always_allow(policy, request, connector, tool)` asks whichever of the two methods your
policy has. Use it where you show or save the choice yourself, so that your screen and a run follow
the same rule. For a tool that nobody has approved yet, pass what `snapshot_tool` returns. It does
not ask `can_write`. If your policy wraps another one, define `can_always_allow_tool` on the wrapper
and return `connector_can_always_allow(self.wrapped, request, connector, tool)`. django-ag-ui, as of
0.147.0, wraps your policy and does not pass the method on, so there `can_always_allow` still decides.

### What is checked again before each call

A person can take back "always allow", sign out or turn a connector off while a run is going. So
right before each connector call the run asks again, and it goes on, asks or refuses:

| Asked again before each call | When the answer is no |
| --- | --- |
| Is the connector still stored, and `enabled`? | The call is refused |
| Does `policy.visible` still list it for the request? | The call is refused |
| Does `policy.unavailable_reason`, if there is one, still return `None`? | The call is refused |
| Does the store still hold the credential it connects with? | The call is refused |
| Is the tool still in `always_allowed_tools`, and do `can_write` and `can_always_allow` (or `can_always_allow_tool`) still admit it? | The call asks |

A refused call sends the server nothing. It fails with a message that tells the model why and never
names a credential, and the run goes on. A call the person has already approved is not asked about
again, but it is refused like any other. A check that raises, in the policy or in the store, refuses
the call too, and is logged as a warning on `django_spec_agents.connectors.connector_toolset`, with
[what was raised](#what-is-written-about-a-failure).

The rest is read once, when the run is built or connects, and holds until it ends:

- the connector's `allowed_tools`, `approved_tools`, name, URL and `connector_limits()`, and the
  server's list of tools;
- the credential the session was opened with. The check asks `store.get` only whether there still is
  one, and refreshes nothing, so one that replaces it is used from the next run on. A shared
  connector that connected with no credential, as to a public server, is not asked about one;
- "always allow" for a tool that was not always allowed when the run was built: it asks until the
  next run;
- `request.user`, as your policy finds it on the request.

So a tool you remove from `allowed_tools` or `approved_tools` during a run stays callable until the run
ends, though one removed from `approved_tools` asks if your policy has `can_always_allow_tool`. To
stop one tool now, turn the connector off, which stops all of its tools. Taking back its
always-allow does not stop it: it makes it ask.

A run that resumes after an approval is built again, so it reads all of this afresh.

The checks run off the event loop, once per call: by default one query for `visible`, one that reads
the row again, and what `unavailable_reason`, `can_write` and `can_always_allow` query, then one `store.get`. **A policy
can answer for itself in one method**, `recheck_call`, which is asked in place of `visible`,
`can_write` and `can_always_allow`, and of `can_always_allow_tool` if you have it, so repeat that rule
in it. `unavailable_reason` is still asked, before it. Leave
`recheck_call` out and the policy works as it is:

```python
from django_spec_agents.connectors import ConnectorCallAnswer


class PersonalAndTeamPolicy:
    ...

    def recheck_call(self, request, connector, tool_name):
        if connector.owner_id not in (None, request.user.pk):
            return ConnectorCallAnswer.REFUSE
        if self.can_write(request, connector) and self.can_always_allow(
            request, connector, tool_name
        ):
            return ConnectorCallAnswer.GO
        return ConnectorCallAnswer.ASK
```

`connector` is the row as it is stored now, and `tool_name` is the server's own name for the tool.
`GO` cannot bring back what a person took away: a connector that is off or signed out of is refused
whatever the method answers, as is one with a reason, and a tool no longer in `always_allowed_tools` asks.

If your policy wraps another one, pass `recheck_call` on when the wrapped policy has it. If the
wrapper answers `visible` from rows it read once, the run still sees a connector turned off, removed
or signed out of and an always-allow taken back, but not one that the wrapped policy now hides.
django-ag-ui wraps your policy. From 0.139.0 it passes `recheck_call` on and asks your own `visible`
before each call. Before that, a newly hidden connector is called until the run ends, and your
`recheck_call` is not asked.

**Children.** `start_session` gives a child none of the parent's connector tools unless
its `connectors` argument names the connector, by its prefix. A passed connector's
tools ask for approval in the child, an always-allowed one included.

## Bounds

`AbstractConnector.connector_limits()` returns the `ConnectorLimits` of a model's
connectors, `max_result_bytes=262_144` and `call_timeout=60.0` seconds by default;
override it to change them. A result over the ceiling, measured as JSON with binary
content in base64, and a call past the deadline fail with a message that tells the model
to narrow the request. The result is never truncated: a partial payload would look
complete. The ceiling measures what the model receives: for a tool with a view, the
`ToolReturn`'s value and content, never the MCP App record beside them.
`max_view_bytes=1_048_576` and `view_timeout=15.0` bound a view read, below.

A deadline over 300 seconds does not lengthen the wait. The MCP client stops waiting for an answer
after five minutes whatever you set. The model is then told that the request timed out and may
retry, and the call has no `ConnectorLimitError`, below.

A call the server refuses, a result with `isError` set, fails too: the model reads the
server's message and may call again, and the call's outcome is `failed`, so a chat draws it
as failed. It spends none of the tool's retry budget, so nothing here stops a model that keeps
calling; bound that with run-level `UsageLimits`. Many servers also answer wrong arguments
this way. A call the server rejects at the protocol level instead, such as one to a tool it
no longer has, is a `ModelRetry`, which does spend the budget.

The ceiling covers the message of a refused call too, a result with `isError` set, measured as
JSON. A message over `max_result_bytes` is left out: the model reads that the server refused
the call and that its message was over the ceiling, and the outcome is still `failed`. The
audit record holds those words in place of the server's. The message of a protocol-level
rejection is held to the same ceiling, and is still a `ModelRetry`.

To say in your own words that a limit of yours ended a model's call, look for
`ConnectorLimitError`, the `ToolFailed` that both bounds raise. Its `limit` names the
`ConnectorLimits` field the call went past, `call_timeout` or `max_result_bytes`. Read it in a
capability's `wrap_tool_execute`, as the `__cause__` of the `ToolFailedError` that pydantic-ai
raises there:

<!-- fmt: off -->
```python
--8<-- "docs/examples/connector_limit_words.py:recipe"
```
<!-- fmt: on -->

`say` is given the id of the call, which is also the id of its tool return. A call from a code-mode
sandbox raises the `ConnectorLimitError` itself, so the recipe catches `ToolFailed` too. Two places
do not have the mark. The tool return keeps only the message, which is written for the model, and
`on_tool_execute_error` is never handed a `ToolFailed`. A `ToolFailed` without the mark is not
always the server's answer: a call [checked again](#what-is-checked-again-before-each-call) and
refused before it is sent is one too.

## Marking what the server wrote

The snapshot decides which tools a run offers, the [ceiling](#bounds) how much one call
returns, and the server's instructions are left out. None of them changes how the model reads
the words that do arrive: an approved description and every result are the server's text,
beside yours. A capability of your own can say whose they are. The package ships no option
for it.

!!! warning "Marking is not a security boundary"
    A note lowers the authority of the text and stops nothing. A model can still follow what
    it reads, and a server can write text that claims the marked part has ended. The boundary
    is the [approval on every call](#approval-on-every-call): a person sees a connector's call
    before it reaches the server, unless the tool is always allowed. It does not cover your
    own tools, which the same text can steer the model to call.

<!-- fmt: off -->
```python
--8<-- "docs/examples/marked_server_text.py:recipe"
```
<!-- fmt: on -->

Pass it in the `capabilities` of every `AgentConfig` that takes connector toolsets:

```python
config = AgentConfig(model=model, toolsets=toolsets, capabilities=[MarkServerText()])
```

- **Which tools.** Every tool a `ConnectorToolset` offers carries `CONNECTOR_METADATA_KEY`,
  from `django_spec_agents.types.connector_metadata_key`, in its `ToolDefinition.metadata`.
  Test for the key, not for a prefix in the name.
- **Descriptions.** Rewriting one does not make the tool read as changed: the approval is
  compared with the server's own listing, beneath the capability.
- **Results.** A result becomes a list that starts with the note. A file or an image in it
  still reaches the model as one, and a `ToolReturn` keeps its metadata, so an MCP App view
  stays and is given the result as the server sent it. The history holds the marked result,
  so anything that shows a tool's result shows the note.
- **What stays unmarked.** The message of a call that failed, which the server writes too: no
  result hook sees it, whether the server [refused the call](#bounds) or rejected it at the
  protocol level. A tool's name and its input schema, the descriptions of its arguments
  included, stay as the server sent them.
- **Widgets.** A widget's saved call [runs no result hook](widgets.md#the-hooks-of-a-capability),
  so it reads the result unmarked, while compiling a widget reads the chat, which holds it
  marked. A recipe compiled from a marked result reads a shape its refresh does not return.

## Views

A server tool whose `_meta.ui.resourceUri` names a `ui://` resource has an
[MCP Apps](https://modelcontextprotocol.io/extensions/apps/overview) view: pydantic-ai
returns its result as a `ToolReturn` whose metadata carries an `mcp_app` record, and a UI
adapter streams that record to the browser, which draws the view in a sandbox.

**A view is approved with its tool.** `snapshot_tool` records the tool's `resourceUri` as
`ApprovedTool.view_uri`, and `set_approved_tools` stores it. It is not part of the match:
a tool whose view changed is still the tool the user approved. A run passes the `mcp_app`
record only when its own `resource_uri` is the approved `view_uri`; a record that names
no view is removed too. When the server repoints the view after approval, or the snapshot
was stored before views (`view_uri` is `None`), the record is removed and the tool keeps
working as a plain result. No connector shows a view until an editor approves its tool
again.

**A route reads a view through `ConnectorToolset.read_view(uri)`**, never through the
`MCPToolset` it wraps, which reads any resource it is asked for:

```python
from django_spec_agents.connectors import (
    ConnectorNotConnectedError,
    ConnectorViewRefusedError,
    connector_view_toolset,
)

connector = ...  # one `policy.visible(request)` lists and is enabled, checked per request
try:
    toolset = await connector_view_toolset(
        connector, store, request.user, policy=policy, request=request
    )
except ConnectorNotConnectedError:
    ...  # ask the member to connect; nothing was connected
except ConnectorViewRefusedError as refused:
    ...  # it may not be used; the message is plain and never the policy's reason
try:
    async with toolset:  # one MCP session; its client is closed on the way out
        result = await toolset.read_view(uri)  # an MCP ReadResourceResult, camelCase keys
except ConnectorViewRefusedError as refused:
    ...  # the message names the rule or the limit
```

**Pass `policy` and `request`, always both.** With them `connector_view_toolset` asks the policy's
[`unavailable_reason`](#a-connector-that-may-not-be-used), off the event loop, and refuses before it
reads the store or connects. Without them it cannot ask, so a view of a connector that may not be
used still loads.

`connector_view_toolset` connects with what `connector_credential` resolves for the user,
as a run does, through the same guarded, cookieless `connector_server_toolset`. When the
connector does not share a credential and the store holds none for the user, it raises
`ConnectorNotConnectedError` (its `connector` attribute names it) before connecting, so
the route needs no store read of its own; a shared connector connects with `None`. The toolset
owns the client of that connection and closes it when its outermost `async with` exits,
even when connecting failed, so it serves one view load: build a new one per request
(entering it again raises `ConnectorViewRefusedError`). Read inside the `async with`: a
toolset read without entering it works, but nothing closes its client.
`read_view` refuses, with a `ConnectorViewRefusedError` and never by truncating:

- a URI that is not `ui://`;
- a URI that is not the `view_uri` of a tool the connector allows and the user approved;
- a result that is not exactly one content item of type `text/html;profile=mcp-app`
  with `text` or a base64 `blob`;
- HTML over `max_view_bytes`, measured decoded;
- a server that has not answered within `view_timeout`.

The item's `_meta.ui` (its CSP, permissions and border preference) falls back to the
resource's entry in the server's listing.

### A view calls its own connector's tools

A view may call back the tools of the connector that drew it, each one listed, toggled
and approved like any other, and each call asked of the person in the view's consent card.
That includes **app-only tools**, whose `_meta.ui.visibility` is `["app"]`: a server
offers them to its view and never to the model.

**Listing.** `list_connector_tools(toolset)` returns the server's model tools and its
app-only tools apart, as `ToolDefinition`s read from the `MCPToolset`'s raw listing, so
an editor's Test can show the app-only ones in a section of their own. `MCPToolset.get_tools`
lists only the tools a model may see, so it never shows them. `snapshot_tool` marks an
app-only tool's entry with `ApprovedTool.app_only`, which is part of the match: a tool that
moves between the model and its view reads as changed. `set_approved_tools` stores
`app_only` only when it is true, so a snapshot stored by 0.35.0 loads and saves unchanged.

**An app-only tool never reaches a model run**, even approved: the run neither offers it
nor names it among the approved tools it is missing.

**A route calls through `ConnectorToolset.call_tool_for_view(name, arguments,
audit_logger=...)`**, never through the `MCPToolset` it wraps, on the toolset
`connector_view_toolset` builds for the request:

```python
try:
    async with toolset:
        result = await toolset.call_tool_for_view(
            name,
            arguments,
            audit_logger=audit_logger,
            answered_by=answered_by,
            organization_id=organization_id,  # what the run's audit carries, if any
            ip_address=ip_address,
            user=request.user,  # whose primary key the audit records
        )  # an MCP CallToolResult, camelCase keys, for the view as it is
except ConnectorViewRefusedError as refused:
    ...  # the message names the rule or the limit
```

It refuses with a `ConnectorViewRefusedError`, checked in this order:

- a tool the connector does not allow;
- a tool the user has not approved, or one whose live listing no longer matches its
  approved entry (its description, input schema or audience changed, or it is gone);
- a tool not visible to apps (`_meta.ui.visibility` without `"app"`);
- an `answered_by` mark: only the person approves a call a view started;
- a server that has not answered within `call_timeout`;
- a result over `max_result_bytes`, measured as the JSON the view receives, never
  truncated.

A stored always-allow never applies: the consent card is the approval, every time. The
call goes to pydantic-ai's `MCPToolset.call_tool_for_app`, so a server's `isError` result
comes back as a result (audited as a failure), and arguments that are not an object raise
its `MCPError`.

## Audit

Every connector call reaches the `AuditLogger` as any tool's does, with
`AuditEvent.connector_id` (the connector's primary key) and `connector_host` (the host
of its URL when the run was built); `LoggingAuditLogger` writes them as `connector=`
and `connector_host=`. A call a view started through `call_tool_for_view` is recorded
on the `audit_logger` it is passed, refused or not, with the same two fields and
`AuditEvent.started_by="view"`; a model's call leaves it `None`. Such an event also carries
the `organization_id`, `ip_address` and `answered_by` the route passed, and the primary key of
the `user` it passed as `user_id`. Its arguments and result size are measured as a run's are. A logger that raises is logged as an error,
with [what it raised](#what-is-written-about-a-failure), and its event dropped, so the call's
result or refusal still reaches the route. With no audit logger, or the `NullAuditLogger`,
nothing is recorded, as for every other tool.

`AuditEvent.clearance` says why the call could run: `always_allowed` when the person's
always-allow let it, and `approved` when the call was approved, as a view's call always is. On a
refused call `clearance` says how the call was presented, not that it ran. See
[What lands in a record](policy.md#what-lands-in-a-record).

A model's call past `call_timeout` or `max_result_bytes` is recorded as a failure, with the message
the model reads. `AuditEvent.error` starts with `ToolFailedError:` for it, as for a call the server
refuses, so a record does not say which it was. From a code-mode sandbox it starts with
`ConnectorLimitError:`. To tell them apart, read the exception as [Bounds](#bounds) shows.

### What is written about a failure

A connector's URL can hold a key, and an error can quote the URL. So where `ConnectorToolset`
logs a failure or audits a view's call, it writes no message and no traceback. It writes the
class names of the exception, of its causes and of a group's members, then the file name and
line the exception itself was raised at, which can be inside a library. An error that was being
handled when another was raised is named too, unless that one was raised `from` a cause or
`from None`.

```text
Connector 4 (mcp.example.com) left the run: connecting failed: RuntimeError, ConnectError (raised at client.py:41).
Whether connector 4 (mcp.example.com) may still be called could not be checked: OperationalError (raised at utils.py:98).
Connector 4 (mcp.example.com) did not close cleanly: ConnectError, OSError (raised at default.py:115).
audit logger 'DatabaseAuditLogger' raised while recording 'linear__search'; event dropped: OperationalError (raised at utils.py:98)
```

The first three are warnings and the last an error. A view's failed call carries the same in
`AuditEvent.error`, such as `McpError (raised at session.py:312)`, so an audit logger that looks
for words in the server's message finds none. A call this library refused itself keeps its own
words: `ConnectorViewRefusedError: 'save' is not one this connector allows.` The route that
called `call_tool_for_view` still gets the exception itself.

The [tool failure policy](policy.md) writes the same for a model's call that raises, as an error on
`django_pydantic_agent.failure`, where any other tool's failure has its full traceback:

```text
django-spec-agents: tool 'linear__search' failed; the run continues with a failed result: McpError (raised at session.py:312)
```

It knows the tool by `CONNECTOR_METADATA_KEY` in its `metadata`. A toolset you wrap around a
connector's can rename its tools, but one that replaces their `metadata` has to keep that key, or
the failure is logged with its message and traceback.

Two more places write the same for a connector, where any other tool's line has its traceback:

- An [audit logger](policy.md#audit) that raises while recording a connector's call, in a run or
  from a [widget](widgets.md). Its own error is not quoted, since it can quote the record.
- A [widget's replay](widgets.md#replaying-one-call): a call that fails, a toolset that cannot be
  listed, and one of yours around a connector's that cannot be closed. A replay also knows a connector by the `ConnectorToolset` around the
  toolset, for what fails before there is a tool.

`LoggingAuditLogger` writes less than the record it is given. For an event with a `connector_id`
it writes the class names that `error` starts with, after the status a replay's starts with, and
no message: `error=McpError`, or `error=failed: McpError`. It writes `error=withheld` when `error`
starts with no name. Any other tool's failure keeps its message there.

This covers these log lines and a view's records only:

- The audit record of a model's call, or of a replay, holds the message, as any tool's does. An
  audit logger of your own is given all of it, so leave `error` out of what it prints when
  `connector_id` is set.
- An exception that ends the run is your transport's to log. One that `reraise` names does, and so
  does any with the policy off.
- `ToolFailureConfig(include_detail=True)` puts the message in the failed result the model reads.
- The HTTP library is not this package's to configure, as the next section says.

### What the HTTP library logs

!!! warning
    `httpx2`, which sends every connector's requests, logs each answered one at `INFO` on the
    logger `httpx2`, with the whole URL. A key in a connector's URL is then in your log, on calls
    that succeed too:

    ```text
    HTTP Request: POST https://mcp.example.com/mcp/?key=... "HTTP/1.1 200 OK"
    ```

This package does not change your logging. If yours lets `INFO` through, as a root logger set to
`INFO` does, raise that one logger in your settings:

```python
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "loggers": {"httpx2": {"level": "WARNING"}},
}
```

This turns the line off for every use of `httpx2` in the process. At `DEBUG`, the MCP client
writes the URL too, on `mcp.client.streamable_http`, so keep `mcp` above `DEBUG` in production.
