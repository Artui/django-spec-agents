from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Any

from django.db import models
from django.http import HttpRequest

from django_spec_agents.named_agents import AbstractNamedAgent
from django_spec_agents.routines import AbstractRoutine, RoutinePolicy


class TeamRoutine(AbstractRoutine):
    """A routine scoped to a team, the stand-in for a consumer's tenant relation."""

    team = models.CharField(max_length=32)

    @classmethod
    def routine_policy(cls) -> RoutinePolicy[TeamRoutine]:
        return OwnRoutinesPolicy()

    @classmethod
    def named_agent_model(cls) -> type[AbstractNamedAgent] | None:
        from tests.named_agents.testapp.models import TeamAgent  # noqa: PLC0415 - another test app

        return TeamAgent


class OwnRoutinesPolicy:
    """A user sees and writes their own routines; staff may edit anyone's on the team."""

    def visible(self, request: HttpRequest) -> Iterable[TeamRoutine]:
        return TeamRoutine.objects.filter(requester=request.user)

    def can_write(self, request: HttpRequest, routine: TeamRoutine) -> bool:
        return routine.requester_id == request.user.pk or request.user.is_staff

    def can_run(self, chain: Sequence[Any], routine: TeamRoutine) -> bool:
        return all(link.is_active for link in chain) and routine.enabled

    def new_routine(self, request: HttpRequest) -> TeamRoutine:
        return TeamRoutine(team="core")
