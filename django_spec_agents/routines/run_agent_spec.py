from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from django_service_specs import (
    DataclassPresenter,
    DataclassValidator,
    PermissionCheck,
    ServiceError,
    ServiceSpec,
)
from pydantic_ai import RunContext
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.messages import ModelRequest
from pydantic_ai.models import ModelRequestContext
from pydantic_ai.tools import ToolDefinition

from django_spec_agents.child_sessions.acting_chain import ActingChain
from django_spec_agents.headless.types.headless_runner import HeadlessRunner
from django_spec_agents.headless.types.run_stop import RunStop
from django_spec_agents.persistence.types.child_lineage_record import ChildLineageRecord
from django_spec_agents.persistence.types.thread_ref import ThreadRef
from django_spec_agents.policy.approvals.granted_approvals import GrantedApprovals
from django_spec_agents.policy.charter.charter_guard import CharterGuard
from django_spec_agents.routines.abstract_routine import AbstractRoutine
from django_spec_agents.routines.authorize_firing import authorize_firing
from django_spec_agents.routines.preapproved_exempt import preapproved_exempt
from django_spec_agents.routines.routine_firing_refused_error import RoutineFiringRefusedError
from django_spec_agents.routines.routine_firing_skipped_error import RoutineFiringSkippedError
from django_spec_agents.routines.types.routine_authoring_tools import ROUTINE_AUTHORING_TOOLS
from django_spec_agents.routines.types.routine_firing import RoutineFiring
from django_spec_agents.routines.types.routine_grant_key import ROUTINE_GRANT_KEY


class _SkippedFiring(RoutineFiringSkippedError, ServiceError):
    """A skip as the kernel's refusal by the operation, so a queue ends the run `finished` with the
    reason, where a failed permission would lapse it and pause the routine."""


class _CanRun(PermissionCheck):
    """The routine exists, `authorize_firing` admits it, and the caller owns its threads.
    Tests: `..._does_not_exist`, `..._not_the_routines_requester`, `..._its_policy_may_not_run`,
    `..._asked_without_arguments_refuses`, `..._a_skip_is_told_to_the_owner_alone`."""

    message = "This routine may not fire as this user."

    def __init__(self, model: type[AbstractRoutine]) -> None:
        self.model = model

    def has_permission(
        self, principal: Any, spec: Any, *, arguments: Mapping[str, Any] | None = None
    ) -> bool:
        if arguments is None:
            return False
        routine = self.model._default_manager.filter(pk=arguments["routine_id"]).first()
        if routine is None:
            return False
        policy = self.model.routine_policy()
        assert policy is not None
        skip = None
        try:
            owner = authorize_firing(policy, routine)
        except RoutineFiringSkippedError as skipped:
            owner, skip = routine.thread_owner(), skipped
        except RoutineFiringRefusedError:
            return False
        if owner.pk != getattr(principal, "pk", None):
            return False
        if skip is not None:
            raise _SkippedFiring(str(skip)) from skip
        return True


class _FiringRecord(AbstractCapability[Any]):
    """Hides the routine-authoring tools, and stamps the grant on the firing's first request."""

    def __init__(self, grant: dict[str, Any]) -> None:
        super().__init__()
        self.grant = grant

    async def prepare_tools(
        self, ctx: RunContext[Any], tool_defs: list[ToolDefinition]
    ) -> list[ToolDefinition]:
        return [tool_def for tool_def in tool_defs if tool_def.name not in ROUTINE_AUTHORING_TOOLS]

    async def before_model_request(
        self, ctx: RunContext[Any], request_context: ModelRequestContext
    ) -> ModelRequestContext:
        first = next(m for m in ctx.messages if isinstance(m, ModelRequest))
        first.metadata = {**(first.metadata or {}), ROUTINE_GRANT_KEY: self.grant}
        return request_context


def run_agent_spec(
    model: type[AbstractRoutine], runner: HeadlessRunner, *, timeout: float
) -> ServiceSpec:
    """The kernel spec a routine's firing runs: `model`'s routine, to its first stop.

    Register it in the queue's registry under the
    [`RoutineSweep`][django_spec_agents.routines.RoutineSweep]'s `spec_name`. It takes the
    sweep's `{"routine_id", "thread_id"}` and runs the routine's prompt on its agent, for its
    requester, into that thread, within `timeout` seconds. It presents the
    [`RunStop`][django_spec_agents.RunStop]: `completed`, `waiting` when a gated call parked
    the thread, `cancelled`, `timed_out` or `error`, so a parked firing ends `SUCCEEDED` with
    `waiting` and the thread's approval card takes it from there.

    Its permission check refuses a routine that does not exist, one
    [`authorize_firing`][django_spec_agents.routines.authorize_firing] refuses, and a caller who
    is not its `thread_owner()`, at enqueue and again on the worker, so a routine or an agent
    disabled in between lapses its firing. When the policy's `can_run` raises
    [`RoutineFiringSkippedError`][django_spec_agents.routines.RoutineFiringSkippedError] instead,
    the check raises it as a kernel `ServiceError` too: the enqueue raises it, and on the worker
    the firing ends `finished`, refused with the reason, so the routine stays on.

    A routine with an `actor` runs as its chain: the named agent and the requester, or the agent
    alone within its charter. The runner gets the chain in `lineage`, saves it on the thread and
    gives it to
    [`act_as_stored_chain`][django_spec_agents.child_sessions.act_as_stored_chain.act_as_stored_chain]
    before this run and every later one. A runner that does not is refused by the
    [`ActingChain`][django_spec_agents.child_sessions.acting_chain.ActingChain] passed to it,
    rather than run as the requester or the steward alone.

    The run gets [`GrantedApprovals`][django_spec_agents.GrantedApprovals] over
    [`preapproved_exempt`][django_spec_agents.routines.preapproved_exempt], marked
    `routine:<pk>`: a pre-approved tool that was gated when granted runs without parking, its
    result marked, and the kernel's own authorization still runs on the call. Any other gated
    call parks. Its first request's `metadata` carries the grant under
    [`ROUTINE_GRANT_KEY`][django_spec_agents.routines.ROUTINE_GRANT_KEY], and the
    routine-authoring tools, `ROUTINE_AUTHORING_TOOLS`, are not offered.

    It declares `atomic=False`, so no transaction spans the run, and `idempotent=False`, so a
    worker that dies mid-run is not run again: the queue reports the firing `lapsed`.
    """

    async def service(user: Any, data: RoutineFiring) -> RunStop:
        routine = await model._default_manager.aget(pk=data.routine_id)
        answered_by = f"routine:{routine.pk}"
        grant = {
            "routine_id": routine.pk,
            "updated_at": routine.updated_at.isoformat(),
            "answered_by": answered_by,
            "tools": [
                {"name": tool.name, "destructive": tool.destructive}
                for tool in routine.get_preapproved_tools()
            ],
        }
        chain = routine.get_chain()
        if not chain:
            raise RoutineFiringRefusedError("It names neither an actor nor a requester.")
        capabilities: list[AbstractCapability[Any]] = [
            GrantedApprovals(preapproved_exempt(routine), answered_by),
            _FiringRecord(grant),
        ]
        chained: dict[str, Any] = {}
        if routine.actor:
            capabilities += [
                ActingChain(chain, id="routine_chain"),
                CharterGuard(id="routine_charter"),
            ]
            root = ThreadRef(data.thread_id, routine.agent_id)
            pairs = [list(pair) for pair in chain]
            chained["lineage"] = ChildLineageRecord(root, 0, None, chain=pairs)
        return await runner.run_to_first_stop(
            routine.agent_id,
            routine.prompt,
            user,
            timeout=timeout,
            thread_id=data.thread_id,
            capabilities=capabilities,
            parent_run_id=None,
            routine_id=str(routine.pk),
            **chained,
        )

    return ServiceSpec(
        service=service,
        permissions=[_CanRun(model)],
        validator=DataclassValidator(RoutineFiring),
        presenter=DataclassPresenter(RunStop),
        atomic=False,
        idempotent=False,
        allow_impersonation=False,
    )


__all__ = ["run_agent_spec"]
