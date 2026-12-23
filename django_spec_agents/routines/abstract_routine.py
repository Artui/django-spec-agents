from __future__ import annotations

from typing import Any, Self
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db import models

from django_spec_agents.named_agents.abstract_named_agent import AbstractNamedAgent
from django_spec_agents.named_agents.types.max_handle_length import MAX_HANDLE_LENGTH
from django_spec_agents.routines.parse_schedule import parse_schedule
from django_spec_agents.routines.types.max_routine_agent_id_length import (
    MAX_ROUTINE_AGENT_ID_LENGTH,
)
from django_spec_agents.routines.types.max_routine_name_length import MAX_ROUTINE_NAME_LENGTH
from django_spec_agents.routines.types.preapproved_tool import PreapprovedTool
from django_spec_agents.routines.types.routine_policy import RoutinePolicy
from django_spec_agents.routines.types.routine_sweep import RoutineSweep
from django_spec_agents.routines.types.schedule import Schedule
from django_spec_agents.types.agent_principal_kind import AGENT_PRINCIPAL_KIND
from django_spec_agents.types.user_principal_kind import USER_PRINCIPAL_KIND


class AbstractRoutine(models.Model):
    """A stored prompt for one agent, its schedule and whom it runs as.

    The consumer subclasses it with its tenant relation and returns its policy from
    `routine_policy()`. `next_fire_at` is `None` while the routine is disabled.

    `requester` is the person it runs for, whoever created it, and `actor` the handle of the named
    agent it runs as, empty for none. With both, it runs only where both may. With an `actor` and
    no `requester` it is a standing duty: the agent alone, within its charter. A routine with an
    `actor` needs `named_agent_model()`. Deleting the requester deletes the routine, which would
    otherwise become a standing duty.
    """

    name = models.CharField(max_length=MAX_ROUTINE_NAME_LENGTH)
    agent_id = models.CharField(max_length=MAX_ROUTINE_AGENT_ID_LENGTH)
    prompt = models.TextField()
    schedule = models.JSONField()
    timezone = models.CharField(max_length=64)
    actor = models.CharField(max_length=MAX_HANDLE_LENGTH, blank=True, default="")
    requester = models.ForeignKey(  # ty: ignore[deprecated]
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="+",
    )
    enabled = models.BooleanField(default=True)
    paused_reason = models.TextField(blank=True, default="")
    preapproved_tools = models.JSONField(blank=True, default=list)
    next_fire_at = models.DateTimeField(null=True, blank=True, db_index=True)
    last_run_id = models.CharField(max_length=255, null=True, blank=True, default=None)
    last_thread_id = models.CharField(max_length=255, null=True, blank=True, default=None)
    created_by = models.ForeignKey(  # ty: ignore[deprecated]
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True

    def get_schedule(self) -> Schedule:
        """The stored schedule, read through `parse_schedule`."""
        return parse_schedule(self.schedule)

    def get_timezone(self) -> ZoneInfo:
        """The IANA zone the schedule's wall times are read in."""
        return ZoneInfo(self.timezone)

    def get_preapproved_tools(self) -> tuple[PreapprovedTool, ...]:
        """The granted tools, each with the destructive flag pinned when it was granted."""
        return tuple(
            PreapprovedTool(name=entry["name"], destructive=entry["destructive"])
            for entry in self.preapproved_tools
        )

    def get_chain(self) -> tuple[tuple[str, str], ...]:
        """Whom a firing acts as, as `(kind, identifier)` pairs: the actor, then the requester."""
        chain = []
        if self.actor:
            chain.append((AGENT_PRINCIPAL_KIND, self.actor))
        if self.requester_id is not None:
            chain.append((USER_PRINCIPAL_KIND, str(self.requester_id)))
        return tuple(chain)

    def thread_owner(self) -> Any:
        """The user a firing's thread belongs to, who answers its approvals.

        The requester, or for a standing duty the actor's sponsor; `None` when there is none.
        """
        agents = self.named_agent_model()
        if self.requester_id is not None or agents is None:
            return self.requester
        agent = agents._default_manager.filter(handle=self.actor).first()
        return None if agent is None else agent.sponsor

    @classmethod
    def named_agent_model(cls) -> type[AbstractNamedAgent] | None:
        """The model whose agents `actor` names; `None`, the default, when none does."""
        return None

    @classmethod
    def routine_policy(cls) -> RoutinePolicy[Self] | None:
        """The policy every read, write and firing goes through; `None` fails the system check."""
        return None

    @classmethod
    def routine_sweep(cls) -> RoutineSweep | None:
        """The queue and spec `run_due_routines` fires this model with; `None` leaves it unswept."""
        return None

    @classmethod
    def thread_waits(cls, thread_id: str, principal: Any) -> bool:
        """Whether the last firing's thread still waits on a person; the host reads its run store.

        `principal` is the routine's `thread_owner()`; with none it is not asked. Return `True`
        while their thread `thread_id` is parked on an approval or a question, and the sweep skips
        the next firing rather than start another beside it. The default, `False`, never skips, so a
        host without a run store fires on schedule.
        """
        return False
