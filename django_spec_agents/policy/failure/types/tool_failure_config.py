from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ToolFailureConfig:
    """Resolved policy for what an unhandled tool exception does to a run.

    Tunes the
    [`ToolFailurePolicy`][django_spec_agents.ToolFailurePolicy]
    capability. On by default, because without it one raising tool ends the whole
    run, discarding the answer the model had assembled and every other tool
    result in the turn.

    The two flags default opposite ways because they answer different questions.
    Whether the run survives is reliability; whether the exception's text reaches
    the model is disclosure, since a message can carry a query, a path or a
    credential, and whatever the model sees also reaches whatever renders the
    transcript. The policy never redacts the operator's copy, whichever way
    ``include_detail`` is set: the full exception goes to the audit logger, and
    to the Python logger whenever the policy converts it, except for a
    connector's tool, whose log line has the error's class names and where it was
    raised, with no message or traceback. A capability that sorts
    after audit can still change what audit records; the
    [`AuditCapability`][django_spec_agents.AuditCapability] states that
    exception.
    """

    enabled: bool = True
    """Whether the ``ToolFailurePolicy`` capability is composed into the agent.
    Set ``False`` to restore the fail-the-run behaviour."""

    include_detail: bool = False
    """Whether the model-facing failure message carries the exception type and
    text. An exception message is written for an operator, not for a model or
    the browser that renders its answer."""

    reraise: tuple[type[BaseException], ...] | None = None
    """Exception types that pass through untouched, ending the run as they would
    without the policy.

    ``None`` means the built-in set: an authorization refusal, in each flavour
    this package's stack raises it — ``django.core.exceptions``'
    ``PermissionDenied``, and ``django_service_specs``' ``NotPermitted`` and
    ``PrincipalUnavailable`` when the kernel is installed. Pass a tuple to
    replace that set wholesale, or ``()`` to convert every exception. Replacing
    means re-listing each of those classes your project can raise to keep
    denials exempt, and it is how a project whose own stack raises another
    refusal class keeps that one exempt too.

    **A denial about the caller is answered, not raised.** A
    ``PermissionCheckDenied`` with stage ``caller`` or ``scope`` raised by a
    ``SpecToolset`` tool's own spec, its ``PrincipalUnavailable`` for the
    run's own deactivated user, and its ``NotPermitted`` for a refused
    impersonation reach the model as a failed result carrying the refusal's
    message, unless a tuple passed here names that class itself (or a subclass
    the error is). Naming ``NotPermitted`` covers the last alone, not the
    classes under it.
    The same denial raised by any other tool, which may have read a row first,
    is not answered.

    **A spent tool retry budget.** Add ``UnexpectedModelBehavior`` (from
    ``pydantic_ai.exceptions``) to end the run when a tool's own ``ModelRetry``
    has no retries left, rather than converting it into a failed result. It
    ends the run for every ``UnexpectedModelBehavior`` a tool raises, including
    a sub-agent's exhausted budget the tool propagates, and ``__cause__``
    cannot tell the two apart.

    **Why a denial about a row is not a tool failure.** A converted denial
    leaves the run alive and the model free to call the same tool on the next
    row, while a failed result stays distinguishable from a "not found" one — so
    a sweep over ids turns a permission boundary into an existence oracle inside
    a single turn. A ``ToolFailed`` spends no retry budget, so nothing bounds the
    sweep but run-level ``UsageLimits``. A spec tool's own denial about the
    caller is raised before any row is looked up, so it reveals nothing a sweep
    could use."""


__all__ = ["ToolFailureConfig"]
