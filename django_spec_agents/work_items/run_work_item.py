from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Mapping
from contextlib import suppress
from dataclasses import KW_ONLY, dataclass, replace
from typing import Any

from asgiref.sync import sync_to_async
from django.core.exceptions import ImproperlyConfigured
from django.utils import timezone
from django_service_specs import (
    DataclassPresenter,
    DataclassValidator,
    PermissionCheck,
    ServiceSpec,
)
from pydantic_ai import DeferredToolRequests
from pydantic_ai.capabilities import AbstractCapability, CapabilityOrdering, WrapRunHandler
from pydantic_ai.run import AgentRunResult
from pydantic_ai.tools import RunContext

from django_spec_agents.child_sessions.acting_chain import ActingChain
from django_spec_agents.child_sessions.child_report import ChildReport
from django_spec_agents.child_sessions.first_run import FIRST_RUN
from django_spec_agents.child_sessions.report_refusal import report_refusal
from django_spec_agents.child_sessions.types.inbound_queue import InboundQueue
from django_spec_agents.headless.types.headless_runner import HeadlessRunner
from django_spec_agents.headless.types.run_stop import RunStop
from django_spec_agents.persistence.types.child_lineage_record import ChildLineageRecord
from django_spec_agents.persistence.types.run_outcome import RunOutcome
from django_spec_agents.policy.charter.charter_guard import CharterGuard
from django_spec_agents.policy.charter.utils import spent_work_budget
from django_spec_agents.utils import chain_pairs, chain_requester, is_standing_duty
from django_spec_agents.work_items.abstract_work_item import AbstractWorkItem
from django_spec_agents.work_items.types.work_dispatch import WorkDispatch
from django_spec_agents.work_items.types.work_state import WorkState
from django_spec_agents.work_items.utils import (
    UNCHECKED,
    authorize_chain,
    settle_stranded,
    written_rows,
)
from django_spec_agents.work_items.work_refused_error import WorkRefusedError

logger = logging.getLogger(__name__)

_STATES = {
    RunOutcome.COMPLETED: WorkState.DONE,
    RunOutcome.WAITING: WorkState.WAITING,
    RunOutcome.CANCELLED: WorkState.CANCELLED,
}
_ENDINGS = {
    WorkState.DONE: RunOutcome.COMPLETED,
    WorkState.FAILED: RunOutcome.ERROR,
    WorkState.REFUSED: RunOutcome.ERROR,
    WorkState.CANCELLED: RunOutcome.CANCELLED,
}

_IN_PART = "Part of it may have been done."
_NONE_DONE = "None of it was done."
_RUN_FAILED = "This work's run failed."
_OUT_OF_TIME = "This work ran out of time."
_TIMED_OUT = f"{_OUT_OF_TIME} {_IN_PART}"
_SPENT = f"This work spent its budget. {_IN_PART}"
_CANCELLED = (WorkState.CANCELLED, "")
_LAST_WRITE_SECONDS = 5.0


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


class _WorkEnded(Exception): ...


@dataclass
class _ItemRun(AbstractCapability[Any]):
    """The item's run, stopped if its item was cancelled or settled first. Its end is recorded
    before its parent is told: the runner may wait on the runs that report starts, and what it then
    says replaces that end. Once a run has ``passed``, the job never tells the parent."""

    mine: Any
    stopped: bool = False
    recorded: WorkState = WorkState.RUNNING
    tried: bool = False
    passed: bool = False
    explained: bool = False
    told_by_job: bool = False
    writing: asyncio.Future[bool | None] | None = None
    ending: asyncio.Future[Any] | None = None
    _: KW_ONLY
    id: str | None = "work_item_ended"

    @property
    def unsettled(self) -> Any:
        """The item, while it is as this run left it: no one cancelled or settled it since."""
        return self.mine.filter(state=self.recorded)

    def get_ordering(self) -> CapabilityOrdering:
        return CapabilityOrdering(wrapped_by=[ChildReport])

    async def for_run(self, ctx: RunContext[Any]) -> AbstractCapability[Any]:
        self.tried, self.explained = True, False
        self.stopped = not await self.unsettled.filter(cancel_requested_at__isnull=True).aexists()
        if self.stopped:
            raise _WorkEnded("This work was cancelled or settled before its run began.")
        self.passed = True
        return self

    async def wrap_run(
        self, ctx: RunContext[Any], *, handler: WrapRunHandler
    ) -> AgentRunResult[Any]:
        try:
            result = await handler()
        except asyncio.CancelledError:
            left = ctx.remaining_time()
            timed_out = left is not None and left <= 0
            await self._stops(*((WorkState.FAILED, _TIMED_OUT) if timed_out else _CANCELLED))
            raise
        except Exception as error:
            spent = spent_work_budget(error)
            await self._stops(WorkState.FAILED, _SPENT if spent else _reason_for(error), spent)
            raise
        parked = isinstance(result.output, DeferredToolRequests)
        await self._stops(WorkState.WAITING if parked else WorkState.DONE, "")
        return result

    async def refuse(self, error: Exception) -> bool:
        """Whether to tell the parent: not when the job does, or someone but this job ended it."""
        if self.tried:
            return True
        self.tried = True
        if self.ending is None:
            written = await self._stops(WorkState.FAILED, _reason_for(error), explained=True)
            return written is not False
        ended = None
        with suppress(Exception):
            ended = await asyncio.wait_for(asyncio.shield(self.ending), _LAST_WRITE_SECONDS)
        if ended is None:
            self.told_by_job = False
            await self._stops(WorkState.FAILED, _reason_for(error), explained=True)
        return ended != 0 and not self.told_by_job

    async def ends(self, write: Awaitable[Any]) -> Any:
        """The job's own last write, which a run it left behind may have to wait for."""
        self.ending = asyncio.ensure_future(write)
        return await asyncio.shield(self.ending)

    async def _stops(self, state: WorkState, reason: str, explained: bool = False) -> bool | None:
        self.writing = asyncio.ensure_future(self._write(state, reason, explained))
        return await asyncio.shield(self.writing)

    async def left(self) -> Any:
        """`unsettled`, once a write that a cancel or a deadline cut the run off from is done."""
        if self.writing is not None:
            await asyncio.shield(self.writing)
        return self.unsettled

    async def _write(self, state: WorkState, reason: str, explained: bool) -> bool | None:
        written = await _record(self.unsettled, state, reason)
        if written:
            self.recorded, self.explained = state, explained
        return written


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
    leaves the item `failed` with a `reason`, and that error is raised. So does a run that
    fails: its `reason` names the kind of error, never its text, which may hold data or a secret.
    With `queue`, the child sessions' inbound queue, the item's parent thread is told of a refusal
    and of either failure, save a run that fails while it is being prepared. An item cancelled
    before its run's first step presents `cancelled`.

    When the model's `WorkQueue` has `enforce_budget`, the item's `budget` goes into the lineage the
    runner saves, so that its thread's runs spend from it together. An item whose budget is zero or
    less is refused.

    A run may fail before it has begun: the `runner` raises first, as on a transport's throttle,
    or says it failed without having run it. The item is `failed`, its `reason` says none of it
    was done, and the job tells the parent, except of an error that is no `Exception`, as when the
    worker is cancelled. A run left behind that begins before that end is written tells the parent
    itself, unless it is cancelled, and the job does not. Nothing tries the work again.

    The item's end is recorded when its own run stops, or is refused by `act_as_stored_chain`
    before it began, and its parent thread is told after that. A
    `runner` may return later, once the runs started inside this one have ended too: the item no
    longer counts as `running` meanwhile. What the runner then returns or raises has the last word,
    unless the item was changed since.

    `queue` is told of a refusal, of a check that raised, or of a run never begun, outside any
    run. When it is a
    [`WakingInboundQueue`][django_spec_agents.child_sessions.waking_inbound_queue.WakingInboundQueue],
    the reply that wakes runs to its first stop before the error is raised, since the worker's
    event loop may close behind it.

    An item delivered again never runs again. It presents how it ended: `completed`, `cancelled`,
    or `error` when it failed or was refused. One still `running` a minute past `timeout` has lost
    its worker, so it is settled as
    [`settle_stranded_work`][django_spec_agents.work_items.settle_stranded_work.settle_stranded_work]
    does and presents `error`. One within that limit, or `waiting`, has no end to present: it is
    left as it is and `WorkRefusedError` is raised with `started`. A run that ends after its item
    was settled or cancelled changes nothing and presents what the item says.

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
        running = mine.filter(state=WorkState.RUNNING)
        wanted = running.filter(cancel_requested_at__isnull=True)
        taken = await mine.filter(state=WorkState.QUEUED).aupdate(
            state=WorkState.RUNNING, started_at=timezone.now()
        )
        if not taken:
            await sync_to_async(settle_stranded)(model, mine, timeout, queue)
            return _ending(await mine.aget())
        item = await mine.aget()

        async def tell(reason: str) -> None:
            await report_refusal(
                queue,
                item.parent,
                item.thread,
                user,
                reason,
                loop_closes=True,
                agents=model.named_agent_model(),
                handle=item.agent,
            )

        try:
            lineage = await sync_to_async(_check)(model, item)
        except Exception as error:
            state, reason = WorkState.FAILED, UNCHECKED
            if isinstance(error, WorkRefusedError):
                state, reason = WorkState.REFUSED, error.reason
            if await _record(running, state, reason):
                await tell(reason)
            raise
        if not await wanted.aexists():
            await running.aupdate(state=WorkState.CANCELLED)
            return _ending(await mine.aget())
        acting = ActingChain(chain_pairs(item.chain), id="work_item_chain")
        ended = _ItemRun(mine)
        token = FIRST_RUN.set((item.thread, ended.refuse))
        try:
            stop = await runner.run_to_first_stop(
                item.agent_id,
                item.task,
                user,
                timeout=timeout,
                thread_id=item.thread_id,
                parent=item.parent,
                lineage=lineage,
                capabilities=[acting, CharterGuard(id="work_item_charter"), ended],
                parent_run_id=item.parent_run_id,
                routine_id=None,
            )
        except BaseException as error:
            if not ended.stopped:
                rows = await ended.left()
                if not ended.explained:
                    reason = _reason_for(error, _IN_PART if ended.tried else _NONE_DONE)
                    ended.told_by_job = (
                        queue is not None and not ended.tried and isinstance(error, Exception)
                    )
                    written = await ended.ends(_record(rows, WorkState.FAILED, reason))
                    if written and ended.told_by_job and not ended.passed:
                        await tell(reason)
                raise
            await _record(running, WorkState.CANCELLED, "")
            if not isinstance(error, Exception):
                raise
            return _ending(await mine.aget())
        finally:
            FIRST_RUN.reset(token)
        state, reason = _STATES.get(stop.outcome, WorkState.FAILED), ""
        if ended.stopped:
            state = WorkState.CANCELLED
        rows = await ended.left()
        if ended.explained and state == WorkState.FAILED:
            settled = await rows.aexists()
        else:
            if state == WorkState.FAILED:
                why = _OUT_OF_TIME if stop.outcome == RunOutcome.TIMED_OUT else _RUN_FAILED
                reason = f"{why} {_IN_PART if ended.tried else _NONE_DONE}"
                ended.told_by_job = queue is not None and not ended.tried
            settled = await ended.ends(rows.aupdate(state=state, reason=reason))
        if settled and ended.told_by_job and not ended.passed:
            await tell(reason)
        if ended.stopped or not settled:
            return _ending(await mine.aget())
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


async def _record(running: Any, state: WorkState, reason: str) -> bool | None:
    """`False`: the item had changed. `None`: the write failed, which may not mask an error."""
    try:
        return bool(await running.aupdate(state=state, reason=reason))
    except Exception:
        logger.exception("Work ended %s, and its item could not be told.", state)
        return None


def _reason_for(error: BaseException, done: str = _IN_PART) -> str:
    """Why, in words for a sponsor: never the error's own, which may hold data or a secret."""
    if isinstance(error, (ImproperlyConfigured, ImportError)):
        return (
            "The server is not set up for this work: a package or a setting may be missing. "
            f"The error its worker got ({type(error).__name__}) says what."
        )
    if isinstance(error, TimeoutError):
        return f"{_OUT_OF_TIME} {done}"
    if not isinstance(error, Exception):
        return f"This work was stopped before it ended. {done}"
    return f"This work ended on an error ({type(error).__name__}). {done}"


def _ending(item: AbstractWorkItem) -> RunStop:
    outcome = _ENDINGS.get(WorkState(item.state))
    if outcome is None:
        raise WorkRefusedError("started", f"This work was started before, and is {item.state}.")
    return RunStop(item.thread_id, "", outcome)


def _check(model: type[AbstractWorkItem], item: AbstractWorkItem) -> ChildLineageRecord:
    """What the item's thread keeps, once its run may start."""
    chain = chain_pairs(item.chain)
    duty = is_standing_duty(chain)
    if chain_requester(chain) is None and not duty:
        raise WorkRefusedError("chain", "This work names no person it is for.")
    _, answers = authorize_chain(model, chain, item.agent_id)
    if duty and str(answers.pk) != item.requester_id:
        raise WorkRefusedError("principal", f"{item.agent!r} has another sponsor now.")
    work_queue = model.work_queue()
    assert work_queue is not None
    if not work_queue.enforce_budget or item.budget is None:
        return replace(item.get_lineage(), budget=None)
    if item.budget <= 0:
        raise WorkRefusedError("budget", "This work's budget allows no spending.")
    return replace(item.get_lineage(), budget=str(item.budget))
