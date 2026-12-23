from __future__ import annotations

import uuid
from collections.abc import Iterable, Sequence
from dataclasses import replace
from decimal import Decimal
from typing import Any, TypeVar

from django.db import router, transaction

from django_spec_agents.persistence.types.child_lineage_record import ChildLineageRecord
from django_spec_agents.persistence.types.thread_ref import ThreadRef
from django_spec_agents.types.agent_principal_kind import AGENT_PRINCIPAL_KIND
from django_spec_agents.utils import chain_pairs, chain_requester, is_standing_duty
from django_spec_agents.work_items.abstract_work_item import AbstractWorkItem
from django_spec_agents.work_items.types.work_source import WorkSource
from django_spec_agents.work_items.utils import authorize_chain, written_rows
from django_spec_agents.work_items.work_refused_error import WorkRefusedError

WorkItemT = TypeVar("WorkItemT", bound=AbstractWorkItem)


def enqueue_work(
    model: type[WorkItemT],
    agent: str,
    task: str,
    chain: Iterable[Sequence[Any]],
    *,
    source: WorkSource = WorkSource.HOST,
    parent: ThreadRef | None = None,
    dedupe_key: str | None = None,
    budget: Decimal | None = None,
    agent_id: str | None = None,
    lineage: ChildLineageRecord | None = None,
    parent_run_id: str | None = None,
) -> WorkItemT:
    """Hand `task` to the named agent `agent`, on behalf of `chain`, and queue its run.

    `chain` is whom the agent works for, as `(kind, identifier)` pairs with the person last:
    `[("user", ana.pk)]`, or the `AgentDeps.chain` of a named agent's run. The agent goes in
    front of it, so work handed on can only narrow what may be done. Identifiers are kept as
    text. A pair of kind `"user"` is read as a person, so never pass a bot's user row as one:
    name an agent `("agent", handle)`.

    An empty chain is a standing duty: the agent works for no one, within its charter. Its
    sponsor answers the approvals, owns the thread and is the item's `requester_id`, and
    `can_delegate` is not asked.

    Raises `WorkRefusedError`, with nothing queued, when a chain that names someone has no person
    at its end, when a standing duty's charter permits no tool, when the chain would hold more
    agents than the queue's `max_chain_length`, when the agent or a link may not act now, when the
    agent does not run `agent_id`, or when its policy's `can_delegate` answers false. A link of a
    kind the model's `principal_resolvers()` does not know may not act. The worker checks all but
    the length again.

    The item and its queue entry are written in one transaction, and the run goes into a fresh
    thread of the agent's configuration. `parent` is the thread of the same person that gets
    its report. With `dedupe_key`, a second call for the same agent and chain returns the first
    item and queues nothing, and one for the same agent and person through another chain is
    refused. `lineage` and `parent_run_id` place the thread in a tree, as a child
    session's start does. It queries, so async code calls it through `sync_to_async`. Needs the
    `[specs]` extra.
    """
    behind = chain_pairs(chain)
    links = ((AGENT_PRINCIPAL_KIND, agent), *behind)
    if chain_requester(links) is None and not is_standing_duty(links):
        raise WorkRefusedError("chain", "Work needs a person it is for at the end of its chain.")
    work_queue = model.work_queue()
    assert work_queue is not None
    if sum(kind == AGENT_PRINCIPAL_KIND for kind, _ in links) > work_queue.max_chain_length:
        limit = work_queue.max_chain_length
        raise WorkRefusedError(
            "max_chain_length", f"This work would pass through more than {limit} agents."
        )
    configuration, requester = authorize_chain(model, links, agent_id)
    thread = ThreadRef(uuid.uuid4().hex, configuration)
    placed = lineage or ChildLineageRecord(parent or thread, 0 if parent is None else 1, None)
    pairs = [list(pair) for pair in links]
    fields: dict[str, Any] = {
        "agent_id": configuration,
        "chain": pairs,
        "task": task,
        "source": source,
        "thread_id": thread.thread_id,
        "parent_thread_id": None if parent is None else parent.thread_id,
        "parent_scope": None if parent is None else parent.scope,
        "parent_run_id": parent_run_id,
        "lineage": replace(placed, chain=pairs).to_json(),
        "budget": budget,
    }
    with transaction.atomic(using=router.db_for_write(model)):
        rows, key = written_rows(model), {"agent": agent, "requester_id": str(requester.pk)}
        if dedupe_key is None:
            item, created = rows.create(**key, **fields), True
        else:
            item, created = rows.get_or_create(**key, dedupe_key=dedupe_key, defaults=fields)
        if created:
            params = {"work_item_id": str(item.pk)}
            item.queue_run_id = work_queue.queue.enqueue(
                work_queue.spec_name, params, actor=requester
            )
            item.save(update_fields=["queue_run_id"])
    if item.chain != pairs:
        raise WorkRefusedError(
            "dedupe_key", f"{dedupe_key!r} already names work through another chain."
        )
    return item
