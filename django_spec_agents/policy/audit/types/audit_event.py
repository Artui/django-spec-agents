from __future__ import annotations

from dataclasses import dataclass

from django_spec_agents.policy.audit.types.call_clearance import CallClearance


@dataclass(frozen=True)
class AuditEvent:
    """A single tool invocation as seen by the audit logger.

    Arguments are stored as a string, typically JSON, to keep records cheap to
    serialize and to discourage retaining sensitive raw values.

    One run-level record rides this shape: a client disconnecting mid-run is
    recorded as ``tool_name="agent.run"``, ``success=False`` and an ``error``
    starting ``"cancelled:"``, so a sink can tell cancelled runs apart without
    widening the [`AuditLogger`][django_spec_agents.AuditLogger] protocol.
    """

    tool_name: str
    arguments_repr: str
    duration_ms: float
    success: bool
    error: str | None = None
    result_size: int | None = None

    organization_id: str | None = None
    """Multi-tenant scope of the acting user. ``None`` at this layer; a custom
    [`AuditLogger`][django_spec_agents.AuditLogger] fills it from its own
    tenancy model, by ``user_id``."""

    target_type: str | None = None
    """Kind of domain object the call acted on. ``None`` at this layer, where
    tool arguments are domain-opaque; a sink that knows its tools can
    classify them."""

    target_id: str | None = None
    """Identifier of the acted-on object, paired with ``target_type``."""

    ip_address: str | None = None
    """Client IP of the request that drove the run, when the view knows it."""

    answered_by: str | None = None
    """Who approved a gated call in the person's place, such as ``routine:<id>`` or
    ``reviewer:<model>``, read from the call's ``answered_by`` metadata, or ``host`` for a
    saved widget's button that runs on one click. ``None`` for a call that needed no
    approval or that a person approved."""

    connector_id: str | None = None
    """The primary key of the connector whose remote tool ran, ``None`` for any other tool."""

    connector_host: str | None = None
    """The host of that connector's URL when the run was built, ``None`` for any other tool."""

    started_by: str | None = None
    """``"view"`` for a call a connector's MCP Apps view started through
    ``call_tool_for_view``, ``"widget"`` for one ``replay_tool_call`` made and for the
    ``widget.compile`` record of ``compile_recipe``, ``None`` for a model's call."""

    chain: tuple[tuple[str, str], ...] | None = None
    """Everyone a named agent's call acts for, as ``(kind, identifier)`` pairs from the
    run's ``deps.chain``: the acting agent first, then whom it works for. ``None`` for a
    run with no named agent."""

    impersonated: tuple[str, str] | None = None
    """The person an impersonated run is logged in as, as a ``(kind, identifier)`` pair such as
    ``("user", "42")``: the ``subject`` of the run's ``deps.principal``. ``user_id`` is the
    actor. Set on every tool's call, though only a spec tool answers as the subject. ``None``
    for any other run. Never a link of ``chain``, which means delegation."""

    user_id: str | None = None
    """The primary key of the run's ``deps.user`` as text, read before the tool runs. ``None``
    for no user, an anonymous one or one with no key, and ``<unprintable>`` for one that raised
    when it was read. A view's call has the user its route passed."""

    clearance: CallClearance | None = None
    """What let the call run: an approval, an always-allow or no need for either. An approval is
    a person's only when ``answered_by`` is ``None``. ``None`` for a record that is no tool call,
    and for a widget's call that was refused before anything cleared it."""


__all__ = ["AuditEvent"]
