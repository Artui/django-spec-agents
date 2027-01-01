from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Iterable, Sequence
from dataclasses import replace
from inspect import isawaitable, iscoroutine
from typing import Any
from urllib.parse import urlsplit

# asgiref's ``iscoroutinefunction`` rather than ``inspect``'s: asgiref also honours
# the marker ``markcoroutinefunction`` and ``sync_to_async`` set, which ``inspect``
# reads only from Python 3.12. On 3.11 ``acall_get_user`` would hand a marked hook
# or a ``sync_to_async`` wrapper to ``sync_to_async``, which refuses it with a
# ``TypeError``; ``call_get_user`` would call it directly and bridge the awaitable,
# one ``async_to_sync`` either way. ty takes asgiref's re-export of ``asyncio``'s
# function for this one and flags it as deprecated whatever Python it targets, so
# the two calls below carry an ignore for that and nothing else.
from asgiref.sync import async_to_sync, iscoroutinefunction, sync_to_async
from django.db import router
from django.db.models import Model
from django.http import HttpRequest, JsonResponse
from django.utils.functional import Promise

from django_spec_agents.types.agent_principal_kind import AGENT_PRINCIPAL_KIND
from django_spec_agents.types.managed import Managed
from django_spec_agents.types.managed_link import ManagedLink
from django_spec_agents.types.user_principal_kind import USER_PRINCIPAL_KIND

# The ``get_user`` hook: sync or async, returning the acting user. Sync hooks may
# use the ORM freely — the async callers below run them off the event loop.
GetUser = Callable[[HttpRequest], Any] | Callable[[HttpRequest], Awaitable[Any]]

# The ``authorize`` predicate: run *after* the acting user is established,
# returning ``True`` to allow. Rejecting denies with 403 (authenticated but
# forbidden), as distinct from ``require_authenticated``'s 401 (no user at all).
# The async caller runs it off the event loop, so reading the ORM stays safe.
AuthorizePredicate = Callable[[HttpRequest], bool]

OnWrite = Callable[[Model], None]

_logger = logging.getLogger(__name__)


def sync_answer(answer: Any) -> Any:
    """What a sync policy call answered; an awaitable is no yes, and a coroutine is closed."""
    if not isawaitable(answer):
        return answer
    if iscoroutine(answer):
        answer.close()
    return False


def log_async_hook(owner: object, hook: str) -> None:
    """Tell the developer that `owner`'s `hook` has to be sync, so its answer was not used."""
    _logger.error(
        "%s.%s is async, and this hook is sync, so its answer was not used: write it with def.",
        type(owner).__qualname__,
        hook,
    )


def is_unawaited(owner: object, hook: str, answer: Any) -> bool:
    """Whether the sync `hook` gave an awaitable, so no answer: it is then closed and logged."""
    if not isawaitable(answer):
        return False
    sync_answer(answer)
    log_async_hook(owner, hook)
    return True


def write_database(row: Model) -> str:
    """With the instance, a router with no answer leaves the row where it was read from."""
    return router.db_for_write(type(row), instance=row)


async def acall_get_user(hook: GetUser, request: HttpRequest) -> Any:
    """Run a ``get_user`` hook from async code, ORM-safe either way."""
    if iscoroutinefunction(hook):  # ty: ignore[deprecated]
        return await hook(request)
    result = await sync_to_async(hook, thread_sensitive=True)(request)
    return await result if isawaitable(result) else result


def call_get_user(hook: GetUser, request: HttpRequest) -> Any:
    """Sync twin of ``acall_get_user`` for the sync catalog views."""
    if iscoroutinefunction(hook):  # ty: ignore[deprecated]
        return async_to_sync(hook)(request)
    result = hook(request)
    if isawaitable(result):
        return async_to_sync(_consume)(result)
    return result


async def _consume(awaitable: Awaitable[Any]) -> Any:
    return await awaitable


def materialize_request_user(request: HttpRequest) -> Any:
    """Force the lazy ``request.user`` and return it — call **off** the loop."""
    user = getattr(request, "user", None)
    getattr(user, "is_authenticated", False)
    return user


async def aauthorize(
    request: HttpRequest,
    *,
    get_user: GetUser | None,
    require_authenticated: bool,
    authorize: AuthorizePredicate | None = None,
) -> int | None:
    """The shared authorize policy, async flavour."""
    if get_user is not None:
        request.user = await acall_get_user(get_user, request)
        user: Any = request.user
    else:
        user = await sync_to_async(materialize_request_user, thread_sensitive=True)(request)
    if require_authenticated and not getattr(user, "is_authenticated", False):
        return 401
    if (
        authorize is not None
        and not await sync_to_async(
            lambda: sync_answer(authorize(request)), thread_sensitive=True
        )()
    ):
        return 403
    return None


def authorize(
    request: HttpRequest,
    *,
    get_user: GetUser | None,
    require_authenticated: bool,
    authorize: AuthorizePredicate | None = None,
) -> int | None:
    """Sync flavour of ``aauthorize``, for the catalog views."""
    if get_user is not None:
        request.user = call_get_user(get_user, request)
        user: Any = request.user
    else:
        user = getattr(request, "user", None)
    if require_authenticated and not getattr(user, "is_authenticated", False):
        return 401
    if authorize is not None and not sync_answer(authorize(request)):
        return 403
    return None


def auth_error_response(status: int) -> JsonResponse:
    """The JSON deny response for an ``authorize`` / ``aauthorize`` status."""
    message = "authentication required" if status == 401 else "forbidden"
    return JsonResponse({"error": message}, status=status)


def acting_agent(deps: Any) -> tuple[str, Any] | None:
    """The handle and principal of the named agent a run acts as, or ``None`` when none does."""
    chain = getattr(deps, "chain", ())
    if not chain and getattr(getattr(deps, "principal", None), "chain", None):
        raise ValueError("These deps carry a principal that has links with no chain.")
    if not chain or chain[0][0] != AGENT_PRINCIPAL_KIND:
        return None
    principal = deps.principal
    return chain[0][1], principal.chain[0] if len(chain) > 1 else principal


def is_impersonation(principal: Any) -> bool:
    """Whether ``principal`` is the kernel's ``Impersonating``, told by its two people."""
    sides = (getattr(principal, side, None) for side in ("actor", "subject"))
    return all(side is not None for side in sides)


def chain_pairs(chain: Iterable[Sequence[Any]]) -> tuple[tuple[str, str], ...]:
    """A chain's ``(kind, identifier)`` pairs as text, so one read back from JSON compares equal."""
    return tuple((str(kind), str(identifier)) for kind, identifier in chain)


def chain_requester(chain: Sequence[tuple[str, str]]) -> str | None:
    """The id of the person a chain works for, its last link; ``None`` when that is no person."""
    return chain[-1][1] if chain and chain[-1][0] == USER_PRINCIPAL_KIND else None


def is_standing_duty(chain: Sequence[Sequence[Any]]) -> bool:
    """Whether a chain is one named agent and no one else: work that no person asked for."""
    return len(chain) == 1 and chain[0][0] == AGENT_PRINCIPAL_KIND


def call_on_write(on_write: OnWrite | None, row: Model) -> None:
    """Hand ``row``, just saved by a tool, to the host's ``on_write`` callback when there is one."""
    if on_write is not None:
        on_write(row)


def who_manages(policy: object, request: HttpRequest, row: Model) -> Managed | None:
    """Who the skill or widget `policy` says manages `row`, or `None` for an ordinary row.

    Asks the policy's optional `managed`; one without it, or where it is `None`, manages no row.
    It is a label to show and refuses nothing. Ask only about a row `policy.visible` lists. It is
    sync and may query. With an async `managed` the row is an ordinary one, and an
    error is logged.

    Lazily translated texts are read in the language active now. A `link` whose `url` is not an
    absolute `http` or `https` one, or whose `label` is blank, is left out with a logged error.
    A `reason` or `link` of another type, as a subclass may have, is handed back as it is.
    """
    ask = getattr(policy, "managed", None)
    answer = ask(request, row) if callable(ask) else None
    if answer is None or is_unawaited(policy, "managed", answer):
        return None
    shown: dict[str, Any] = {"by": str(answer.by)}
    reason, link = getattr(answer, "reason", None), getattr(answer, "link", None)
    if isinstance(reason, Promise):
        shown["reason"] = str(reason)
    if isinstance(link, ManagedLink):
        shown["link"] = _shown_link(policy, row, link)
    return replace(answer, **shown)


def _shown_link(policy: object, row: Model, link: ManagedLink) -> ManagedLink | None:
    """`link` as plain `str`, or `None` when it cannot be shown; the log leaves out its `url`."""
    shown = replace(link, url=str(link.url).strip(), label=str(link.label))
    if shown.label.strip() and _is_absolute_http(shown.url):
        return shown
    _logger.error(
        "%s.managed gave %s %s a link that is left out: it needs a label, and an absolute http "
        "or https url.",
        type(policy).__qualname__,
        type(row).__name__,
        row.pk,
    )
    return None


def _is_absolute_http(url: str) -> bool:
    # ``urlsplit`` drops a line break or a tab inside a URL, so those are refused before it.
    if " " in url or not url.isprintable():
        return False
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    return parts.scheme in ("http", "https") and bool(parts.hostname)
