from __future__ import annotations

from collections.abc import Mapping
from dataclasses import KW_ONLY, dataclass
from typing import Any

from asgiref.sync import sync_to_async
from django_service_specs import (
    DataclassPresenter,
    DataclassValidator,
    PermissionCheck,
    ServiceSpec,
)
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.tools import RunContext

from django_spec_agents.child_sessions.acting_chain import ActingChain
from django_spec_agents.child_sessions.report_refusal import report_refusal
from django_spec_agents.child_sessions.types.inbound_queue import InboundQueue
from django_spec_agents.headless.types.headless_runner import HeadlessRunner
from django_spec_agents.headless.types.run_stop import RunStop
from django_spec_agents.persistence.types.run_outcome import RunOutcome
from django_spec_agents.policy.charter.charter_guard import CharterGuard
from django_spec_agents.utils import chain_pairs, chain_requester, is_standing_duty
from django_spec_agents.work_items.abstract_work_item import AbstractWorkItem
from django_spec_agents.work_items.types.work_dispatch import WorkDispatch
from django_spec_agents.work_items.types.work_state import WorkState
from django_spec_agents.work_items.utils import authorize_chain, written_rows
from django_spec_agents.work_items.work_refused_error import WorkRefusedError

_STATES = {
    RunOutcome.COMPLETED: WorkState.DONE,
    RunOutcome.WAITING: WorkState.WAITING,
    RunOutcome.CANCELLED: WorkState.CANCELLED,
}


class _IsRequester(PermissionCheck):
    """The item exists and is for the caller. A test per conjunct: `..._that_is_gone`,
    `..._for_someone_else`, `..._asked_without_arguments`."""

    message = "This work is not for this user."

    def __init__(self, model: type[AbstractWorkItem]) -> None:
        self.model = model

    def has_permission(
        self, principal: Any, spec: Any, *, arguments: Mapping[str, Any] | None = None
    ) -> bool:
        if arguments is None:
            return False
        item = written_rows(self.model).filter(pk=arguments["work_item_id"]).first()
        return item is not None and item.requester_id == str(getattr(principal, "pk", None))


class _WorkCancelled(Exception): ...


@dataclass
class _StopCancelled(AbstractCapability[Any]):
    """Stops a run whose item was cancelled before it claimed the thread, unseen by the runner."""

    item: Any
    stopped: bool = False
    _: KW_ONLY
    id: str | None = "work_item_cancelled"

    async def for_run(self, ctx: RunContext[Any]) -> AbstractCapability[Any]:
        self.stopped = await self.item.filter(state=WorkState.CANCELLED).aexists()
        if self.stopped:
            raise _WorkCancelled("This work was cancelled before its run began.")
        return self


def run_work_item(
    model: type[AbstractWorkItem],
    runner: HeadlessRunner,
    *,
    timeout: float,
    queue: InboundQueue | None = None,
) -> ServiceSpec:
    """The kernel spec a worker runs a queued work item with, to its first stop.

    Register it in the queue's registry under the
    [`WorkQueue`][django_spec_agents.work_items.WorkQueue]'s `spec_name`. It takes the
    `{"work_item_id"}` that `enqueue_work` sends, and runs the item's task on its agent's
    configuration, into the item's thread, within `timeout` seconds. It presents the
    [`RunStop`][django_spec_agents.RunStop]: a run that parks on an approval ends `waiting`,
    and the thread takes it from there, as a routine's does.

    Nothing is trusted from when the item was queued. The worker refuses a chain with no
    person at its end, looks every link up again, and asks the agent's `can_delegate` again. A
    standing duty, the agent alone, is refused instead when its charter permits no tool or the
    agent has another sponsor than when it was queued. An
    item refused there becomes `refused` with its `reason`, no run starts, and
    `WorkRefusedError` is raised. A check that raises anything else, as a malformed chain does,
    leaves the item `failed` with a `reason`, and that error is raised. With `queue`, the child
    sessions' inbound queue, the item's parent thread is told of either, as it is of a run that
    failed. An item that is no longer queued, such as a cancelled one, runs nothing and presents
    `cancelled`, and so does one cancelled before its run's first step.

    The run itself acts as the chain in the item's `lineage`, which the runner saves on the thread
    and gives to
    [`act_as_stored_chain`][django_spec_agents.child_sessions.act_as_stored_chain.act_as_stored_chain],
    with `principals=model.principal_resolvers()`, before this run and every later one. A runner
    that does not is refused by the
    [`ActingChain`][django_spec_agents.child_sessions.acting_chain.ActingChain] passed to it.

    It declares `atomic=False` and `idempotent=False`, as a routine's firing spec does.
    """

    async def service(user: Any, data: WorkDispatch) -> RunStop:
        rows = await sync_to_async(written_rows)(model)
        mine = rows.filter(pk=data.work_item_id)
        taken = await mine.filter(state=WorkState.QUEUED).aupdate(state=WorkState.RUNNING)
        item = await mine.aget()
        cancelled = RunStop(item.thread_id, "", RunOutcome.CANCELLED)
        if not taken:
            return cancelled
        try:
            await sync_to_async(_check)(model, item)
        except Exception as error:
            state, reason = WorkState.FAILED, "This work could not be checked."
            if isinstance(error, WorkRefusedError):
                state, reason = WorkState.REFUSED, error.reason
            await mine.aupdate(state=state, reason=reason)
            await report_refusal(queue, item.parent, item.thread, user, reason)
            raise
        if not await mine.filter(state=WorkState.RUNNING).aexists():
            return cancelled
        acting = ActingChain(chain_pairs(item.chain), id="work_item_chain")
        cancel = _StopCancelled(mine)
        state = WorkState.FAILED
        try:
            stop = await runner.run_to_first_stop(
                item.agent_id,
                item.task,
                user,
                timeout=timeout,
                thread_id=item.thread_id,
                parent=item.parent,
                lineage=item.get_lineage(),
                capabilities=[acting, CharterGuard(id="work_item_charter"), cancel],
                parent_run_id=item.parent_run_id,
                routine_id=None,
            )
            stop = cancelled if cancel.stopped else stop
            state = _STATES.get(stop.outcome, WorkState.FAILED)
        except Exception:
            if not cancel.stopped:
                raise
            stop, state = cancelled, WorkState.CANCELLED
        finally:
            await mine.aupdate(state=state)
        return stop

    return ServiceSpec(
        service=service,
        permissions=[_IsRequester(model)],
        validator=DataclassValidator(WorkDispatch),
        presenter=DataclassPresenter(RunStop),
        atomic=False,
        idempotent=False,
        allow_impersonation=False,
    )


def _check(model: type[AbstractWorkItem], item: AbstractWorkItem) -> None:
    chain = chain_pairs(item.chain)
    duty = is_standing_duty(chain)
    if chain_requester(chain) is None and not duty:
        raise WorkRefusedError("chain", "This work names no person it is for.")
    _, answers = authorize_chain(model, chain, item.agent_id)
    if duty and str(answers.pk) != item.requester_id:
        raise WorkRefusedError("principal", f"{item.agent!r} has another sponsor now.")
    item.get_lineage()
