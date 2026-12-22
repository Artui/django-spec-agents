from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

from asgiref.sync import sync_to_async
from django.http import HttpRequest
from django_service_specs import (
    DataclassPresenter,
    DataclassValidator,
    PermissionCheck,
    ServiceSpec,
)

from django_spec_agents.child_sessions.acting_chain import ActingChain
from django_spec_agents.child_sessions.send_report import send_report
from django_spec_agents.child_sessions.types.inbound_queue import InboundQueue
from django_spec_agents.headless.types.headless_runner import HeadlessRunner
from django_spec_agents.headless.types.run_stop import RunStop
from django_spec_agents.persistence.types.run_outcome import RunOutcome
from django_spec_agents.utils import chain_pairs, chain_requester
from django_spec_agents.work_items.abstract_work_item import AbstractWorkItem
from django_spec_agents.work_items.types.work_dispatch import WorkDispatch
from django_spec_agents.work_items.types.work_state import WorkState
from django_spec_agents.work_items.utils import authorize_chain, written_rows
from django_spec_agents.work_items.work_refused_error import WorkRefusedError

logger = logging.getLogger(__name__)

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
    person at its end, looks every link up again, and asks the agent's `can_delegate` again. An
    item refused there becomes `refused` with its `reason`, no run starts, and
    `WorkRefusedError` is raised. With `queue`, the child sessions' inbound queue, the item's
    parent thread is told, as it is of a run that failed. An item that is no longer queued, such
    as a cancelled one, runs nothing and presents `cancelled`.

    The run itself acts as the chain:
    [`ActingChain`][django_spec_agents.child_sessions.acting_chain.ActingChain] is passed to the
    runner beside the item's `lineage`, which the runner saves on the thread and gives to
    `child_lineage_for` with `principals=model.principal_resolvers()` on every later run.

    It declares `atomic=False` and `idempotent=False`, as a routine's firing spec does.
    """

    async def service(user: Any, data: WorkDispatch) -> RunStop:
        rows = await sync_to_async(written_rows)(model)
        mine = rows.filter(pk=data.work_item_id)
        taken = await mine.filter(state=WorkState.QUEUED).aupdate(state=WorkState.RUNNING)
        item = await mine.aget()
        if not taken:
            return RunStop(item.thread_id, "", RunOutcome.CANCELLED)
        try:
            await sync_to_async(_check)(model, item)
        except WorkRefusedError as error:
            await mine.aupdate(state=WorkState.REFUSED, reason=error.reason)
            await _tell_parent(queue, item, user, error.reason)
            raise
        acting = ActingChain(
            chain_pairs(item.chain), model.principal_resolvers(), id="work_item_chain"
        )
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
                capabilities=[acting],
                parent_run_id=item.parent_run_id,
                routine_id=None,
            )
            state = _STATES.get(stop.outcome, WorkState.FAILED)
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
    )


def _check(model: type[AbstractWorkItem], item: AbstractWorkItem) -> None:
    chain = chain_pairs(item.chain)
    if chain_requester(chain) is None:
        raise WorkRefusedError("chain", "This work names no person it is for.")
    authorize_chain(model, chain, item.agent_id)


async def _tell_parent(
    queue: InboundQueue | None, item: AbstractWorkItem, user: Any, reason: str
) -> None:
    if queue is None or item.parent is None:
        return
    request = HttpRequest()
    request.user = user
    try:
        await send_report(
            queue,
            item.parent,
            item.thread,
            agent_id=item.agent_id,
            output=reason,
            outcome="failed",
            request=request,
        )
    except Exception:
        logger.exception("Work item %s could not report its refusal.", item.pk)
