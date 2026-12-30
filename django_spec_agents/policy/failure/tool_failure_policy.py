from __future__ import annotations

import logging
from typing import Any

from django.core.exceptions import PermissionDenied as DjangoPermissionDenied
from pydantic_ai import ModelRetry, RunContext
from pydantic_ai.capabilities import AbstractCapability, CapabilityOrdering
from pydantic_ai.exceptions import ToolFailed
from pydantic_ai.messages import ToolCallPart
from pydantic_ai.tools import ToolDefinition

from django_spec_agents.policy.failure.describe_failure import describe_failure
from django_spec_agents.policy.failure.types.tool_failure_config import ToolFailureConfig
from django_spec_agents.policy.failure.utils import PolicyToolFailed, is_vouched_for_the_caller
from django_spec_agents.types.connector_metadata_key import CONNECTOR_METADATA_KEY

_logger = logging.getLogger("django_pydantic_agent.failure")
_CALLER_STAGES = frozenset({"caller", "scope"})


class ToolFailurePolicy(AbstractCapability[Any]):
    """Turns an unhandled tool exception into a failed result the model can read.

    Without it, a tool that raises takes the run down: the transport emits
    ``RUN_ERROR``, the turn ends, and everything the model produced is discarded
    along with every other tool result in the round. One broken integration costs
    the whole answer.

    It hangs off ``on_tool_execute_error``, which is a correctness point rather
    than a stylistic one: pydantic-ai does **not** call that hook for control-flow
    exceptions (``SkipToolExecution`` / ``CallDeferred`` / ``ApprovalRequired``),
    retry signals or failure signals. The approval interrupt the tool guard
    depends on therefore passes through untouched, and so does a ``ModelRetry``
    while the tool has retries left, where a hand-rolled ``except Exception``
    around the handler would swallow them and quietly disable the gate. The
    policy neither spends nor grants retries; what it changes is the end of a
    tool's own budget, below.

    The re-raise is ``pydantic_ai.exceptions.ToolFailed``, so the model sees a
    result marked failed rather than one reading as success. (Precisely, a
    private subclass of it: pydantic-ai's control flow treats it as a
    ``ToolFailed``, and a trace records the subclass's name as the exception
    type.) A failed result spends no retry budget, so bound a persistently
    broken tool with run-level ``UsageLimits`` rather than expecting this to
    stop the model calling it.

    **Nothing is swallowed.** An exception this converts is logged with its
    traceback to the ``django_pydantic_agent.failure`` logger first, and an
    ``AuditCapability`` in the same chain still records the failure against the
    tool that caused it. What changes is only who the failure stops. That
    logger hears only about what this converts: not a call another capability
    recovered or answered for, not a refusal passing through, and not an
    exception pydantic-ai never hands to an error hook, such as a tool's own
    ``ToolFailed``, or its ``ModelRetry`` while it has retries left.

    **A connector's failure is logged without its message or traceback**, since either can
    quote a URL that holds a key. The line, still an error that names the tool, ends with
    the exception's class names and where it was raised, and the failed result carries no
    cause, so what logs that result later prints neither, unless ``include_detail`` put the
    message in it. A connector's tool is known by
    the ``CONNECTOR_METADATA_KEY`` marker on its definition, which a toolset wrapped
    around the connector's has to keep.

    **It converts last.** Pinned outermost, and placed first by ``build_agent``,
    so its ``on_tool_execute_error`` is the last of every capability's to run
    (pydantic-ai runs that hook innermost first). Every other capability's error
    hook is handed the exception the tool raised, never this policy's redacted
    copy: a step recorder such as harness's ``StepPersistence`` logs the tool's
    failure, and a capability that recovers answers before anything is
    converted. What an earlier hook raised in the exception's place is that
    capability's answer, and passes through when it is one pydantic-ai gives the
    model itself: a ``ToolFailed`` already carries its own message for the
    model, and a ``ModelRetry`` spends the tool's retry budget. Once that is
    spent the run ends with ``UnexpectedModelBehavior``, which pydantic-ai
    raises after every error hook has run, so this never sees it.

    **A tool's own ``ModelRetry`` with no retries left is converted.** While
    the tool has retries left pydantic-ai never hands its ``ModelRetry`` to an
    error hook. Once they are spent it raises ``UnexpectedModelBehavior`` in
    its place from inside the call, which does reach the error hooks, so this
    logs it and converts it into a failed result like any other exception,
    where without the policy the run would end. A capability's ``ModelRetry``
    is different: pydantic-ai checks its budget outside the error hooks, so it
    still ends the run when the budget is spent. The default carries a cost,
    since the tool keeps executing on later calls and its side effects repeat,
    bounded by the model taking the failed result's "do not retry" (with
    ``include_detail`` off) or by pydantic-ai's default request limit. Naming
    ``UnexpectedModelBehavior`` in ``ToolFailureConfig.reraise`` ends the run
    instead, and ends it for a sub-agent's exhausted budget a tool propagates too.

    **A refusal about a row ends the run; a refusal about the caller does not.**
    A denial the kernel's ``PermissionCheckDenied`` marks as stage ``caller`` or
    ``scope``, a ``PrincipalUnavailable``, and a refused impersonation reach the model
    as a failed result carrying the refusal's own message, whatever ``include_detail`` says,
    and is logged at warning with no traceback, unless ``reraise`` names its own
    class. Every other refusal ends the run as it would without the policy — see
    ``ToolFailureConfig.reraise``, which is also how a project exempts more, or
    nothing at all.
    """

    def __init__(self, config: ToolFailureConfig | None = None) -> None:
        self._config = config if config is not None else ToolFailureConfig()
        self._reraise = _denial_types() if self._config.reraise is None else self._config.reraise
        self._staged, self._unavailable = _caller_denial_types()

    def get_ordering(self) -> CapabilityOrdering:
        """Pin the policy as an **outermost** capability.

        pydantic-ai runs ``on_tool_execute_error`` hooks innermost first, so
        the outermost one runs last: whatever else is composed sees the tool's
        exception before this converts it. ``build_agent`` also places it first
        in its list, which keeps it last among other outermost capabilities,
        since list order breaks ties within a tier.
        """
        return CapabilityOrdering(position="outermost")

    async def on_tool_execute_error(
        self,
        ctx: RunContext[Any],
        *,
        call: ToolCallPart,
        tool_def: ToolDefinition,
        args: Any,
        error: Exception,
    ) -> Any:
        about_the_caller = self._is_about_the_caller(error)
        if isinstance(error, self._reraise) and not (about_the_caller and not self._named(error)):
            # Not logged here: the error reaches the transport intact; a traceback would lie.
            raise error
        if isinstance(error, (ModelRetry, ToolFailed)):
            raise error
        if about_the_caller:
            _logger.warning(
                "django-spec-agents: tool %r refused the caller; the run continues",
                tool_def.name,
            )
            raise PolicyToolFailed(f"The {tool_def.name} tool refused the call: {error}") from error
        if _is_a_connectors(tool_def):
            _logger.error(
                "django-spec-agents: tool %r failed; the run continues with a failed result: %s",
                tool_def.name,
                describe_failure(error),
            )
            raise PolicyToolFailed(self._message(tool_def.name, error)) from None
        _logger.exception(
            "django-spec-agents: tool %r failed; the run continues with a failed result",
            tool_def.name,
            exc_info=error,
        )
        raise PolicyToolFailed(self._message(tool_def.name, error)) from error

    def _named(self, error: Exception) -> bool:
        """Whether ``reraise`` names the caller denial's own class, not only a base of it."""
        if self._config.reraise is None:
            return False
        own = self._staged + self._unavailable
        return type(error) in self._reraise or any(
            isinstance(error, c) and issubclass(c, own) for c in self._reraise
        )

    def _is_about_the_caller(self, error: Exception) -> bool:
        """Whether a spec tool vouched ``error`` refuses the caller, so it shows no row."""
        if not is_vouched_for_the_caller(error):
            return False
        if isinstance(error, self._staged):
            return getattr(error, "stage", None) in _CALLER_STAGES
        return bool(self._staged)

    def _message(self, tool_name: str, error: Exception) -> str:
        """The model-facing text."""
        if self._config.include_detail:
            return f"The {tool_name} tool failed: {type(error).__name__}: {error}"
        return (
            f"The {tool_name} tool failed and returned no result. "
            "The failure has been recorded; do not retry the same call."
        )


def _is_a_connectors(tool_def: ToolDefinition) -> bool:
    """By ``ConnectorToolset``'s marker, a dict: any other value there is some tool's own."""
    return isinstance((tool_def.metadata or {}).get(CONNECTOR_METADATA_KEY), dict)


def _denial_types() -> tuple[type[BaseException], ...]:
    """The default pass-through set: an authorization refusal, in each flavour."""
    try:
        from django_service_specs import NotPermitted, PrincipalUnavailable  # noqa: PLC0415 - the [specs] extra
    except ImportError:
        return (DjangoPermissionDenied,)
    return (DjangoPermissionDenied, NotPermitted, PrincipalUnavailable)


def _caller_denial_types() -> tuple[
    tuple[type[BaseException], ...], tuple[type[BaseException], ...]
]:
    """The kernel's staged denial, and its refusal of a principal that cannot act."""
    try:
        from django_service_specs import PermissionCheckDenied, PrincipalUnavailable  # noqa: PLC0415 - the [specs] extra
    except ImportError:
        return (), ()
    return (PermissionCheckDenied,), (PrincipalUnavailable,)


__all__ = ["ToolFailurePolicy"]
