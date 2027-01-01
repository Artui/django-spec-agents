from __future__ import annotations

from typing import Any, ClassVar

from django.db import models

from django_spec_agents.named_agents.abstract_named_agent import AbstractNamedAgent
from django_spec_agents.named_agents.types.max_handle_length import MAX_HANDLE_LENGTH
from django_spec_agents.persistence.types.child_lineage_record import ChildLineageRecord
from django_spec_agents.persistence.types.thread_ref import ThreadRef
from django_spec_agents.work_items.types.work_queue import WorkQueue
from django_spec_agents.work_items.types.work_source import WorkSource
from django_spec_agents.work_items.types.work_state import WorkState


class AbstractWorkItem(models.Model):
    """One piece of work for one named agent, for the person at the end of its chain or no one.

    The consumer subclasses it and returns its named agent model from `named_agent_model()` and
    its queue from `work_queue()`; a system check refuses a model that leaves one out. Create
    one only with `enqueue_work`, which checks the chain. `chain` holds `[kind, identifier]`
    pairs, `agent` first and the person last, whose id `requester_id` repeats for queries. In a
    standing duty the chain is the agent alone, and `requester_id` is its steward's id.
    `agent_id` is the configuration it was queued for, and with `thread_id` names its thread.
    `parent_thread_id` and `parent_scope` are the thread its report goes to, when there is one.
    `budget` is in dollars: yours to read, or what the runs of its thread may spend together when
    its `WorkQueue` has `enforce_budget`.
    `started_at` is when a worker took it, and `cancel_requested_at` when its run was asked to stop.
    """

    agent = models.CharField(max_length=MAX_HANDLE_LENGTH)
    agent_id = models.CharField(max_length=255)
    chain = models.JSONField()
    requester_id = models.CharField(max_length=255, db_index=True)
    task = models.TextField()
    source = models.CharField(max_length=16, default=WorkSource.HOST)
    state = models.CharField(max_length=16, default=WorkState.QUEUED)
    reason = models.TextField(blank=True, default="")
    thread_id = models.CharField(max_length=255, db_index=True)
    parent_thread_id = models.CharField(max_length=255, null=True, blank=True, db_index=True)
    parent_scope = models.CharField(max_length=255, null=True, blank=True)
    parent_run_id = models.CharField(max_length=255, null=True, blank=True)
    lineage = models.JSONField()
    budget = models.DecimalField(max_digits=12, decimal_places=4, null=True, blank=True)
    dedupe_key = models.CharField(max_length=255, null=True, blank=True)
    queue_run_id = models.CharField(max_length=255, null=True, blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    cancel_requested_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(
                fields=["agent", "requester_id", "dedupe_key"],
                name="%(app_label)s_%(class)s_dedupe",
            ),
        ]

    @classmethod
    def named_agent_model(cls) -> type[AbstractNamedAgent] | None:
        """The model whose agents this one's items are for; `None` fails the system check."""
        return None

    @classmethod
    def work_queue(cls) -> WorkQueue | None:
        """The queue its items run on and the cap on their chains; `None` fails the system check."""
        return None

    @classmethod
    def principal_resolvers(cls) -> Any:
        """The kernel's `PrincipalResolvers` that turn a chain's pairs back into principals.

        People and the agents of `named_agent_model()`. Override it with
        `named_agent_principals(model, principal_resolvers=...)` when a chain may hold another
        kind. Pass it to `act_as_stored_chain` as `principals=`. Needs the `[specs]` extra.
        """
        from django_spec_agents.named_agents.named_agent_principals import (  # noqa: PLC0415 - the [specs] extra
            named_agent_principals,
        )

        model = cls.named_agent_model()
        assert model is not None
        return named_agent_principals(model)

    @property
    def thread(self) -> ThreadRef:
        """The thread the item runs in."""
        return ThreadRef(self.thread_id, self.agent_id)

    @property
    def parent(self) -> ThreadRef | None:
        """The thread the item reports to, or `None`."""
        if self.parent_thread_id is None:
            return None
        return ThreadRef(self.parent_thread_id, self.parent_scope)

    def get_lineage(self) -> ChildLineageRecord:
        """What the item's thread keeps of where it sits and whom its runs act as."""
        return ChildLineageRecord.from_json(self.lineage)
