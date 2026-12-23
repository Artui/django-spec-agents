from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from django_spec_agents.utils import is_impersonation


# Not frozen: pydantic-ai's UI adapter assigns ``deps.state = state``, which a frozen
# dataclass refuses. Deps are per-run and never shared, so the mutability is contained.
@dataclass
class AgentDeps:
    """Per-run dependencies handed to the agent as ``ctx.deps``.

    Pydantic-AI's seam for threading request-scoped values into a run: tools,
    toolsets and capabilities read them off ``RunContext.deps`` instead of
    closing over a request, which is what lets one agent serve many requests.
    ``spec_tools``' ``SpecToolset`` already reads
    ``ctx.deps.user`` as its default user extractor, so a run given these deps
    binds the acting user with nothing passed at the call site.

    For more per-run context, subclass this and build it in your transport's
    ``deps_factory`` (``AGUIServer(deps_factory=...)`` for django-ag-ui); the
    fields below are the ones the framework itself reads. The factory belongs to
    the transport rather than to ``AgentConfig`` because the deps are per-request
    and the config is not — an agent built once serves every run.
    """

    user: Any
    """The acting Django user (``request.user``), or ``None`` for an
    unauthenticated run. ``Any`` because it is a Django boundary: a ``User``, an
    ``AnonymousUser``, or a project's own model.

    **Required, with no default.** Pydantic-AI types ``deps`` as
    ``AgentDepsT = None`` and never validates it, so nothing downstream would
    catch a run built without one. A registry tool does not fail closed the way a
    spec tool does: it runs with no user context, audit records it with the
    fields it has, and the answer reads like any other. Saying ``user=None`` is
    one word, and it is a decision rather than an omission."""

    ip_address: str | None = None
    """The client IP this run was driven from, stamped onto every audit event
    [`AuditCapability`][django_spec_agents.AuditCapability]
    records. Per-run, so it belongs here rather than on the capability's
    constructor — a transport that closes over an IP has an agent good for one
    request. The constructor argument remains the right home for a value that is
    genuinely fixed for the endpoint, and an unset run falls back to it."""

    state: Any = None
    """AG-UI shared state for this run, **inbound only**.

    Present so the deps satisfy ``StateHandler``: the UI adapter validates the
    client's ``RunAgentInput.state`` into this field, and drops the state with a
    ``UserWarning`` when the deps type does not match. Nothing emits
    ``STATE_SNAPSHOT`` / ``STATE_DELTA`` back — a tool has to return those itself
    as ``ToolReturn`` metadata.

    ``None`` keeps the default transport-agnostic: the adapter passes a raw
    mapping through unvalidated. Seed it with a Pydantic model instance to get
    validation, which the adapter runs against ``type(deps.state)``.
    """

    progress: Callable[..., None] | None = None
    """Where a spec's ``progress(...)`` calls go for this run, or ``None``.

    A django-service-specs ``ProgressReporter``: a callable
    ``(progress, *, total, message, meta) -> None``. ``SpecToolset`` reads this
    field by name and forwards it into the dispatch pool, so a service that
    declares a ``progress`` parameter reports to whatever the caller passed.
    Typed structurally rather than as the Protocol, which lives in an optional
    dependency.

    **Nothing here constructs one.** Where a report should go is a transport's
    decision — an SSE frame, a task record, a log line — and a substrate that
    picked one would have chosen a transport it does not own. ``None`` is the
    honest default and costs nothing: the kernel substitutes its no-op, so a
    service declaring ``progress`` runs unchanged whether or not anyone is
    listening. A transport that wants the reports on the wire supplies the sink
    from its ``deps_factory`` and emits the events itself."""

    call_context: dict[str, Any] = field(default_factory=dict)
    """The run's context: one plain ``dict`` of values every tool call may read.

    ``SpecToolset`` reads this field by name and hands each dispatch a **copy**
    of it as the kernel's ``call_context``, with the tool's name under
    ``action``, ``"agent"`` under ``transport``, both replacing an entry the
    run put there, and ``request``, ``view`` and ``format`` set to ``None``
    where the run put none. So:

    - the run's entries reach every call of the run as the same objects -- the
      request a run arrived on, under ``request``, is the one a serializer, a
      permission check or a spec callable declaring ``request`` reads;
    - what a stage writes to the context during one call does not reach the
      next call, nor this dict: two calls of one run may run at once, and each
      carries its own ``action``.

    A new ``dict`` per deps, never a shared default. Whoever starts the run
    fills it, typically a transport's ``deps_factory``. A project's own deps
    type without this field gets an empty context per call."""

    principal: Any = None
    """Whom ``SpecToolset`` dispatches as, or ``None`` for ``user``, the default.

    Set it for a run that does not act as its user alone. A named agent's run
    carries the kernel's ``ActingFor`` here, the agent first and the person it works
    for last, and a spec runs only where every one of them may run it; ``user``
    stays the person, so threads, spend and the UI keep their meaning.
    ``act_as_named_agent`` sets it together with ``chain``. Set ``user`` before
    that call, never with ``replace`` after it: ``principal`` keeps the first
    person.

    A run logged in as somebody else carries the kernel's ``Impersonating``: spec
    tools answer as its ``subject``, and ``user`` stays its ``actor``, so the thread,
    memory and spend are the actor's. Any other ``user`` beside one, or a ``chain``,
    raises ``ValueError``."""

    chain: tuple[tuple[str, Any], ...] = ()
    """The links of ``principal`` as ``(kind, identifier)`` pairs, the actor first.

    A named agent alone, with no person behind it, is a standing duty: ``user`` is then ``None``,
    and the run is held to ``charter``.

    What a queue carries in place of ``principal``, which cannot be serialized: a
    named agent is ``("agent", handle)`` and a person ``("user", primary key)``. The
    first pair is also what tells memory and connectors that an agent acts. Empty,
    the default, for a run that acts as its user.

    A chain needs a ``principal``, and a principal with links of its own needs a
    chain: either alone raises ``ValueError``. A principal with no links may stand
    without one."""

    mentioned_agents: tuple[str, ...] = ()
    """The handles of the named agents the person mentioned in this conversation.

    The transport fills it, once it has resolved each mention as the run's user:
    ``delegate_to`` is offered only when it is not empty, and hands work to no
    other agent. Empty, the default, offers nothing."""

    charter: Any = field(default=None, compare=False)
    """What bounds the named agent this run acts as, for ``CharterGuard`` to enforce.

    ``act_as_named_agent`` and ``act_as_stored_chain`` set it from the agent's row. Never build
    one yourself. ``None`` in a run that acts as no named agent."""

    def __post_init__(self) -> None:
        """Refuse half of an acting chain, which some readers would take for a person's run."""
        if self.chain and self.principal is None:
            raise ValueError("These deps carry a chain with no principal to act as.")
        if not self.chain and getattr(self.principal, "chain", None):
            raise ValueError("These deps carry a principal that has links with no chain.")
        if not is_impersonation(self.principal):
            return
        if self.chain:
            raise ValueError("These deps carry an impersonation, which is no link of a chain.")
        if self.principal.actor != self.user:
            raise ValueError(
                "These deps carry an impersonation whose actor is not their user. Set user to the "
                "actor: the run's thread, memory and spend are theirs, never the subject's."
            )


__all__ = ["AgentDeps"]
